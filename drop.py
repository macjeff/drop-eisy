#!/usr/bin/env python3
#fork from https://github.com/exking/udi-mqtt-pg3
# Drop (Chandler Systems) plugin for eisy. Drop devices publish to the eisy's own MQTT
# broker (port 1884); this file connects to it, creates a node per device and turns each
# message into node values. extras.py holds the totals, alarms and history built on top.
# Every node class below handles one Drop device type: updateInfo() reads one MQTT message,
# and its drivers (ST, GV1...) are the values shown in eisy. Values go through
# extras.SafeNode.setDriver, which drops null/NaN before the eisy sees them.
from typing import Dict, List

import udi_interface
from copy import deepcopy
import os
import sys
import logging
import threading
import datetime
import paho.mqtt.client as mqtt
import json
import time
import version
import extras
import phone_alerts
import say_alerts

LOGGER = udi_interface.LOGGER
Custom = udi_interface.Custom

dropCtrlAddress='dropctrl'
devicesFile='./ddevices.json'
dropCtrlName='Drop'
dropTopic = 'drop_connect'
mapFile = './dmap.json'
setupFlagFile = './hub_restarted.flag'
stateFile = './dstate.json'

# device types that can report a water leak
leakDefs = ('DROPHUB', 'DROPPV', 'DROPPC', 'DROPLEAK', 'DROPRO')

class DeviceAddressMap:

    def __init__(self):
        self.map:Dict[str,str]={}
        self.load()

    def load(self)->bool:
        if not os.path.exists(mapFile):
            return False
        try:
            with open(mapFile, 'r') as json_file:
                self.map = json.load(json_file)
            return True
        except Exception as ex:
            LOGGER.error("failed loading the dev map file {}".format (ex))
            return False

    def save(self)->bool:
        try:
            with open(mapFile, 'w') as json_file:
                json.dump(self.map, json_file)
        except Exception as ex:
            LOGGER.error("failed saving the dev map file {}".format (ex))
            return False

    @staticmethod
    def getPG3Address(addr:str)->str:
        if addr == None:
            return None
        return addr.replace("-","").replace("_","").lower()


    #convert device address to address recognized by PG3 and store in the dect
    def addHub(self, pg3_addr:str, dev_addr:str)->bool:
        if pg3_addr == None or dev_addr == None:
            return False
        if pg3_addr not in self.map:
            self.map[pg3_addr]=dev_addr
        self.save()
        return True 

    def addDevice(self, pg3_addr:str, pg3_hub_addr:str, dev_addr:str):
        if pg3_addr == None or pg3_hub_addr == None or dev_addr == None:
            return False
        if pg3_addr not in self.map:
            self.map[pg3_addr]=pg3_hub_addr+"_"+dev_addr
        self.save()
        return True

    #returns the hub and end device addresses in an array
    #0 = hub
    #1 = device
    def getHubAndEndDevice(self, pg3_addr:str):
        m:str = self.getDevice(pg3_addr)
        if m == None:
            return None
        try:
            return m.split("_")
        except Exception as ex:
            return None

    #returns the actual device address
    def getDevice(self, addr)->str:
        if addr == None:
            return None
        return self.map.get(addr)

deviceAddressMap=DeviceAddressMap()
        
class Controller(extras.SafeNode):
    global dropCtrlAddress
    global dropCtrlName
    global dropTopic
    global polyglot 

    id='DROPCTRL'
    def __init__(self, polyglot):
        super().__init__(polyglot, dropCtrlAddress, dropCtrlAddress, dropCtrlName)
        self.Parameters = Custom(polyglot, 'customparams')
        #self.name = "MQTT Controller"
        self.name = dropCtrlName 
        self.address = dropCtrlAddress 
        self.primary = self.address
        self.mqtt_server = "localhost"
        self.mqtt_port = 1884
        self.mqtt_user = None
        self.mqtt_password = None
        self.devlist = None
        # example: [ {'id': 'sonoff1', 'type': 'switch', 'status_topic': 'stat/sonoff1/power', 'cmd_topic': 'cmnd/sonoff1/power'} ]
        self.status_topics = [dropTopic+'/#']
        # Maps to device IDs
        self.status_topics_to_devices: Dict[str, str] = {}
        self.mqttc = None
        self.valid_configuration = False
        self.started = time.time()
        self.next_report = 0
        self.config_wait = 20
        self.add_lock = threading.Lock()
        self.last_seen = {}
        self.leaks = {}
        self.batteries = {}
        self.flow_since = {}
        self.low_battery = 20
        self.stale_hours = 24
        self.salt_stale_hours = 720
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.extra = extras.Extras(self)
        self._params = {}
        self.persist_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'persist')
        os.makedirs(self.persist_dir, exist_ok=True)

        self.poly.subscribe(polyglot.START, self.start, dropCtrlAddress)
        self.poly.subscribe(polyglot.CUSTOMPARAMS, self.parameter_handler)
        self.poly.subscribe(polyglot.CUSTOMTYPEDDATA, self.checkbox_handler)
        # self.poly.subscribe(polyglot.POLL, self.poll)
        self.poly.subscribe(polyglot.STOP, self.stop)
        self.poly.subscribe(polyglot.CONFIG, self.config_handler)

        self.poly.addNode(self)
        self.poly.ready()

    def saved_devices(self):
        """The plugin's own list of devices: eisy does not always send its list at startup."""
        try:
            with open(devicesFile) as f:
                return json.load(f)
        except Exception:
            return {}

    def remember_devices(self):
        saved = self.saved_devices()
        now = dict(saved)
        for address, node in self._devices():
            now[address] = {'address': address, 'nodeDefId': node.id, 'name': node.name, 'primaryNode': node.primary}
        if now != saved:
            try:
                with open(devicesFile, 'w') as f:
                    json.dump(now, f)
            except OSError as ex:
                LOGGER.error('Could not save the device list: {}'.format(ex))

    def _config_nodes(self):
        return (self.poly.getConfig() or {}).get('nodes') or []

    def addAllNodes(self): 
        # give eisy a moment to send its device list
        for _ in range(self.config_wait):
            if self._config_nodes():
                break
            time.sleep(1)
        nodes = self.saved_devices()
        for node in self._config_nodes():
            nodes[node['address']] = node          # what eisy says wins
        self._add_missing(nodes.values())
        LOGGER.info("Done adding nodes, ...")
        self.valid_configuration=True

    def config_handler(self, config):
        """The device list can arrive late."""
        if self.valid_configuration and (config or {}).get('nodes'):
            self._add_missing(config['nodes'])
            self.extra.nodes_changed()

    def _add_missing(self, nodes):
        with self.add_lock:
            # hubs first: their devices hang off them
            for node in sorted(nodes, key=lambda n: n['nodeDefId'] != 'DROPHUB'):
                nodeDef, address = node['nodeDefId'], node['address']
                if nodeDef == "DROPCTRL" or nodeDef in extras.virtualDefs or self.poly.getNode(address) is not None:
                    continue
                if nodeDef == "DROPHUB":
                    self.addHub(address, node['name'])
                else:
                    self.addDevice(nodeDef, address, node['name'])

    def _no_capacity(self, address)->bool:
        for node in (self.poly.getConfig() or {}).get('nodes') or []:
            if node.get('address') == address:
                for driver in node.get('drivers') or []:
                    if driver.get('driver') == 'WVOL':
                        return float(driver.get('value') or 0) == 0
        return False

    def shut_water(self, hub):
        topic_address = deviceAddressMap.getDevice(hub.address)
        if topic_address:
            LOGGER.warning("Water ran too long: shutting it off (auto_shutoff_minutes)")
            self.mqtt_pub("drop_connect/{}/cmd/255".format(topic_address), json.dumps({"water": 0}))

    def addHub(self, address, name)->udi_interface.Node:
        self.poly.addNode(DropHub(self.poly,address,self.poly.getValidName(name)))
        return self.poly.getNode(address)

    def addDevice(self, nodeDef:str, endDeviceAddress:str, devName:str):
        if nodeDef == None:
            return
        devNode = None
        if nodeDef == "DROPSOFT" and "filter" in devName.lower() and self._no_capacity(endDeviceAddress):
            LOGGER.warning("{} is a filter: removing softener-only fields".format(devName))
            nodeDef = "DROPFILT"
        if nodeDef == "DROPSOFT":
            devNode=DropSoftener(self.poly, self, endDeviceAddress, devName)
        elif nodeDef == "DROPFILT":
            devNode=DropFilter(self.poly, self, endDeviceAddress, devName)
        elif nodeDef == "DROPSALT":
            devNode=DropSalt(self.poly, self, endDeviceAddress, devName)
        elif nodeDef == "DROPPV":
            devNode=DropPV(self.poly, self, endDeviceAddress, devName)
        elif nodeDef == "DROPPC":
            devNode=DropPC(self.poly, self, endDeviceAddress, devName)
        elif nodeDef == "DROPLEAK":
            devNode=DropLeakDetector(self.poly, self, endDeviceAddress, devName)
        elif nodeDef == "DROPRO":
            devNode=DropRO(self.poly, self, endDeviceAddress, devName)
        elif nodeDef == "DROPALRT":
            devNode=DropAlert(self.poly, self, endDeviceAddress, devName)

        if devNode == None:
            LOGGER.error("invalid nodedef id {}".format(nodeDef))
            return
        self.poly.addNode(devNode)
        #address map should already have them

    def checkbox_handler(self, data):
        self.extra.checkboxes(data)
        if self.valid_configuration:
            self.extra.nodes_changed()
            with self.lock:
                self.extra.tick()

    def parameter_handler(self, params):
        self.poly.Notices.clear()
        self.extra.noticed = {}
        self.Parameters.load(params)
        self._params = dict(params or {})
        LOGGER.info("Started MQTT controller")
        self.mqtt_server = self.Parameters["mqtt_server"] or 'localhost'
        self.mqtt_port = int(self.Parameters["mqtt_port"] or 1884)

        # show every setting on the Configuration page (one save for all of them)
        missing = {k: '{:g}'.format(v) for k, v in extras.SETTINGS.items() if k not in (params or {})}
        if missing:
            params = dict(params or {}, **missing)
            self.Parameters.load(params, True)
        self.extra.settings(params)
        self.low_battery = self.extra.cfg['low_battery'] or 20
        self.stale_hours = self.extra.cfg['stale_hours'] or 24
        self.salt_stale_hours = self.extra.cfg['salt_stale_hours'] or 720
        if self.valid_configuration:
            self.extra.nodes_changed()
            with self.lock:
                self.extra.tick()
        self._setup_notice()

        return True

    def _setup_notice(self):
        """Pop up the one-time setup step until the Drop Hub has been restarted once (the hub then
        announces itself, which clears this and is remembered)."""
        try:
            if not os.path.exists(setupFlagFile):
                self.poly.Notices['setup_hub'] = ('Turn on MQTT in the Drop app (System | Advanced | Configure MQTT, '
                                                  'your eisy IP address, port 1884) and then restart the Drop Hub once '
                                                  '(menu ... | Restart Hub) before using.')
        except Exception as ex:
            LOGGER.error("Failed to show the setup notice: {}".format(ex))

    def _setup_done(self):
        try:
            self.poly.Notices.delete('setup_hub')
            if not os.path.exists(setupFlagFile):
                with open(setupFlagFile, 'w') as f:
                    f.write('1')
        except Exception as ex:
            LOGGER.error("Failed to clear the setup notice: {}".format(ex))

    def start(self):
        global profileSent
        # The eisy refuses the device definitions if they arrive before it has finished setting
        # up this plugin ("instance NLS is null"): try again every few seconds until it accepts.
        tries = 0
        while not profileSent and tries < 12:
            tries += 1
            time.sleep(5)
            profileSent = sendProfile(polyglot)
        self.addAllNodes()
        if not profileSent:
            polyglot.updateProfile()
        self.poly.setCustomParamsDoc()
        phone_alerts.watch(self, '_params')
        say_alerts.watch(self, '_params')
        # saveTypedParams() in some udi_interface releases never sends: publish the list directly
        Custom(self.poly, 'customtypedparams').load(extras.CHECKBOXES, True)

        self.mqttc = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.mqttc.on_connect = self._on_connect
        self.mqttc.on_disconnect = self._on_disconnect
        self.mqttc.on_message = self._on_message
        self.mqttc.is_connected = False

        #self.mqttc.username_pw_set(self.mqtt_user, self.mqtt_password)
        try:
            self.mqttc.connect(self.mqtt_server, self.mqtt_port, 10)
            self.mqttc.loop_start()
        except Exception as ex:
            LOGGER.error("Error connecting to Poly MQTT broker {}".format(ex))
            return False

        # 1.2.6 wrote the temperature into Power Lost: clear a value that is neither No nor Yes
        for address, node in list(self.poly.getNodes().items()):
            if node.id == 'DROPALRT':
                try:
                    if float(node.getDriver('GV2') or 0) not in (0, 1):
                        node.setDriver('GV2', 0)
                except (TypeError, ValueError):
                    pass
        # keep an active leak counted across a restart
        for address, node in list(self.poly.getNodes().items()):
            if node.id in leakDefs:
                try:
                    if float(node.getDriver('ST') or 0) > 0:
                        self.leaks[address] = 1
                except (TypeError, ValueError):
                    pass
        self.setDriver('ST', 1)
        hubs = [a for a, n in list(self.poly.getNodes().items()) if n.id == 'DROPHUB']
        rebuild = self.extra.rebuild_cost_devices(hubs)
        self.extra.nodes_changed()
        self._rollup()
        self.extra.tick()
        if rebuild:
            threading.Timer(15.0, self.poly.restart).start()
        threading.Thread(target=self._ticker, daemon=True).start()
        LOGGER.info("Start")

    def _devices(self):
        return [(a, n) for a, n in list(self.poly.getNodes().items())
                if a != self.address and n.id not in extras.virtualDefs]

    def stale_limit(self, node):
        """Hours of silence before a device counts as not reporting. The salt sensor only
        reports when its salt level changes, so it gets a much longer limit."""
        return self.salt_stale_hours if node.id == 'DROPSALT' else self.stale_hours

    def _rollup(self):
        now = time.time()
        stale = low = 0
        for address, node in self._devices():
            if now - self.last_seen.get(address, self.started) > self.stale_limit(node) * 3600:
                stale += 1
            level = self.batteries.get(address)
            if level is not None and level <= self.low_battery:
                low += 1
        self.setDriver('GV1', sum(self.leaks.values()))
        self.setDriver('GV2', low)
        self.setDriver('GV3', stale)

    def _ticker(self):
        while not self.stopping.wait(60):
            try:
                self.tick()
            except Exception as ex:
                LOGGER.error("Failed to update timers {}".format(ex))

    def tick(self):
        with self.lock:
            now = time.time()
            # eisy can miss what is sent while devices are still being added: send it all again
            if now >= self.next_report:
                self.next_report = now + 3600
                for node in list(self.poly.getNodes().values()):
                    node.reportDrivers()
            for address, node in self._devices():
                node.setDriver('GV20', int((now - self.last_seen.get(address, self.started)) / 60))
            for address, since in list(self.flow_since.items()):
                node = self.poly.getNode(address)
                if node is not None:
                    node.setDriver('GV10', int((now - since) / 60))
            self._rollup()
            self.extra.tick(now)
            self.remember_devices()

    def record(self, node, payload):
        try:
            data = json.loads(payload)
        except Exception:
            return
        with self.lock:
            address = node.address
            now = time.time()
            self.last_seen[address] = now
            node.setDriver('GV20', 0)
            if 'leak' in data:
                leak = 1 if data['leak'] else 0
                if leak != self.leaks.get(address, 0):
                    node.reportCmd('DON' if leak else 'DOF')
                self.leaks[address] = leak
            if 'battery' in data:
                try:
                    self.batteries[address] = float(data['battery'])
                except (TypeError, ValueError):
                    pass
            if node.id == 'DROPHUB':
                if 'curFlow' in data:
                    if float(data['curFlow'] or 0) > 0:
                        since = self.flow_since.setdefault(address, now)
                        node.setDriver('GV10', int((now - since) / 60))
                    else:
                        self.flow_since.pop(address, None)
                        node.setDriver('GV10', 0)
                if 'usedToday' in data:
                    self._yesterday(node, data['usedToday'])
            self.extra.on_data(node, data, now)
            self._rollup()
            self.extra._controller(now)

    def _yesterday(self, node, used):
        try:
            with open(stateFile) as f:
                state = json.load(f)
        except Exception:
            state = {}
        today = datetime.date.today()
        last = state.get(node.address)
        if last and last[0] == str(today - datetime.timedelta(days=1)):
            node.setDriver('GV11', last[1])
        if last and last[0] == str(today) and last[1] == used:
            return
        state[node.address] = [str(today), used]
        try:
            with open(stateFile, 'w') as f:
                json.dump(state, f)
        except Exception as ex:
            LOGGER.error("failed saving water use {}".format(ex))

    def _add_status_topics(self, dev, status_topics: List[str]):
        for status_topic in status_topics:
            self.status_topics.append(status_topic)
            self.status_topics_to_devices[status_topic] = Controller._get_device_address(dev)

    def _on_connect(self, mqttc, userdata, flags, rc, properties):
        if rc == 0:
            LOGGER.info("Poly MQTT Connected, subscribing...")
            self.mqttc.is_connected = True
            results = []
            for stopic in self.status_topics:
                results.append((stopic, tuple(self.mqttc.subscribe(stopic))))
            for (topic, (result, mid)) in results:
                if result == 0:
                    LOGGER.info(
                        "Subscribed to {} MID: {}, res: {}".format(topic, mid, result)
                    )
                else:
                    LOGGER.error(
                        "Failed to subscribe {} MID: {}, res: {}".format(
                            topic, mid, result
                        )
                    )
            for node in self.poly.getNodes():
                if node != self.address:
                    self.poly.getNode(node).query()
        else:
            LOGGER.error("Poly MQTT Connect failed")

    def _on_disconnect(self, mqttc, userdata, disconnect_flags, rc, properties):
        self.mqttc.is_connected = False
        if rc != 0:
            LOGGER.warning("Poly MQTT disconnected, trying to re-connect")
            try:
                self.mqttc.reconnect()
            except Exception as ex:
                LOGGER.error("Error connecting to Poly MQTT broker {}".format(ex))
                return False
        else:
            LOGGER.info("Poly MQTT graceful disconnection")

    #adds a hub node if necessary
    def _getHubNode(self, hubAddr:str, name:str=None):
        hubId = DeviceAddressMap.getPG3Address(hubAddr)
        hubNode = self.poly.getNode(hubId)
        if hubNode == None:
            LOGGER.debug("creating a hub node for {}".format(hubId))
            try:
                if name == None:
                    name=hubId
                hubNode = self.addHub(hubId, hubAddr)
                if hubNode == None:
                    LOGGER.error("failed creating a hubnode for {}".format(hubId))
                    return None
                deviceAddressMap.addHub(hubId, hubAddr)
                self.extra.nodes_changed()
            except Exception as ex:
                LOGGER.error("Failed making hub node for {}, exception = {}".format(hubId, ex))
                return None
        return hubNode

    def _getPG3Node(self, hubAddr:str):
        hubId = DeviceAddressMap.getPG3Address(hubAddr)
        return self.poly.getNode(hubId)

    def _processDiscovery(self, hubAddr:str, devAddr:str, payload:str):
        if payload == None or hubAddr == None:
            return
        devName:str = None
        devType:str = None
        try:
            data = json.loads(payload)
            if 'name' in data:
                devName = data['name']
            if 'devType' in data:
                devType = data['devType']
        except Exception as ex:
            LOGGER.error("Failed to parse discovery payload as Json: {} {}".format(ex, payload))
            return 

        if devType == None:
            return 

        hubNode = self._getHubNode(hubAddr,devName)
        devNode = None
        if devType == "hub":
            return 
        devNode = hubNode.addEndNode(devType, devAddr, devName)
        if devNode == None:
            return
        deviceAddressMap.addDevice(devNode.address, hubNode.address, devAddr)
        self.extra.nodes_changed()
        self.remember_devices()
        self.poly.Notices.delete('restart_hub')
        

    def _processHubData(self,hubAddr:str, payload:str):
        hubNode = self._getPG3Node(hubAddr)
        if hubNode == None:
            self._ask_restart_hub()
            return
        hubNode.updateInfo(payload, None)
        self.record(hubNode, payload)


    def _processDeviceData(self,hubAddr:str, devId:str, payload:str):
        hubNode = self._getPG3Node(hubAddr)
        if hubNode == None:
            return
        devAddress=hubNode.address+devId
        devNode = self.poly.getNode(devAddress)
        if devNode == None:
            LOGGER.debug("couldn't find the node for {}".format(hubAddr))
            self._ask_restart_hub()
            return

        devNode.updateInfo(payload, None)
        self.record(devNode, payload)

    def _ask_restart_hub(self):
        self.poly.Notices['restart_hub'] = ('Some Drop devices are not known yet. In the Drop app go to System | Advanced, '
                                            'menu (...) on each Hub, Restart Hub (or unplug the Hub for 10 seconds). Needed once.')

    def _on_message(self, mqttc, userdata, msg):
        if not self.valid_configuration:
            return
        payload = msg.payload.decode("utf-8")
        LOGGER.debug("Received {} from {}".format(payload, msg.topic))
        topic_list = msg.topic.split("/")
        try:
            if topic_list[1] == "discovery":
                self._setup_done()
                self._processDiscovery(topic_list[2],topic_list[3], payload)
            else:
                devId = topic_list[3]
                self._learn_address(topic_list[1], devId)
                if devId == "255":
                    self._processHubData(topic_list[1], payload)
                else:
                    self._processDeviceData(topic_list[1], devId, payload)

        except Exception as ex:
            LOGGER.error("Failed to process message {}".format(ex))

    def _learn_address(self, hubAddr:str, devId:str):
        """Remember the real Drop address of every hub and device we hear from.
        Commands (water, bypass, protect mode) look the address up here. Before this, the list was
        only filled when a hub announced itself, so after a plugin update it stayed empty and
        every command to the Drop was silently dropped."""
        try:
            hubId = DeviceAddressMap.getPG3Address(hubAddr)
            if hubId is None or devId is None:
                return
            changed = False
            if hubId not in deviceAddressMap.map:
                deviceAddressMap.map[hubId] = hubAddr
                changed = True
            if devId != "255":
                devKey = hubId + devId
                if devKey not in deviceAddressMap.map:
                    deviceAddressMap.map[devKey] = hubId + "_" + devId
                    changed = True
            if changed:
                deviceAddressMap.save()
        except Exception as ex:
            LOGGER.error("Failed to remember the Drop address {}: {}".format(hubAddr, ex))

    def _dev_by_topic(self, topic):
        return self.status_topics_to_devices.get(topic, None)

    @staticmethod
    def _get_device_address(dev) -> str:
        return dev["id"].lower().replace("_", "").replace("-", "_")[:14]

    def mqtt_pub(self, topic, message):
        self.mqttc.publish(topic, message, retain=False)

    def stop(self):
        self.stopping.set()
        self.extra.save(force=True)
        self.setDriver("ST", 0)
        if self.mqttc is None:
            return
        self.mqttc.loop_stop()
        self.mqttc.disconnect()
        LOGGER.info("MQTT is stopping")

    def query(self, command=None):
        for node in self.poly.getNodes().values():
            node.reportDrivers()

    def discover(self, command=None):
        pass

    def restart(self, command=None):
        LOGGER.warning('Restart Plugin command received, restarting in 2 seconds')
        threading.Timer(2.0, self.poly.restart).start()

    def testalert(self, command=None):
        phone_alerts.test(self, '_params')
        say_alerts.test(self, '_params')

    commands = {"DISCOVER": discover, "RESTART": restart, "TESTALERT": testalert}
    drivers = [
        {"driver": "ST", "value": 1, "uom": 2},
        # active leaks, low batteries, devices not reporting
        {"driver": "GV1", "value": 0, "uom": 56},
        {"driver": "GV2", "value": 0, "uom": 56},
        {"driver": "GV3", "value": 0, "uom": 56},
    ]


class DropHub(extras.SafeNode):
    id="DROPHUB"

    drivers = [
        #leak detectd
        {"driver": "ST", "value": 0, "uom": 25},
        #current water flow
        {"driver": "WATERF", "value": 0, "uom": 143},
        #peak water flow
        {"driver": "GV2", "value": 0, "uom": 143},
        #water used today 
        {"driver": "WVOL", "value": 0, "uom": 69},
        #average water used in the last 30 days
        {"driver": "GV3", "value": 0, "uom": 69},
        #current system pressure
        {"driver": "WATERP", "value": 0, "uom": 138},
        #low system pressure today
        {"driver": "GV4", "value": 0, "uom": 138},
        #high system pressure today
        {"driver": "GV5", "value": 0, "uom": 138},
        #water on/off: no value until the hub reports it (a start-up default of Off looked like the water was shut off)
        {"driver": "GV6", "value": None, "uom": 78},
        #bypass on/off
        {"driver": "GV7", "value": None, "uom": 78},
        #pMode
        {"driver": "GV8", "value": 0, "uom": 25},
        #bat level
        {"driver": "BATLVL", "value": 0, "uom": 51},
        #notification
        {"driver": "GV9", "value": 0, "uom": 25},
        #minutes water has been running
        {"driver": "GV10", "value": 0, "uom": 45},
        #water used yesterday
        {"driver": "GV11", "value": 0, "uom": 69},
        #minutes since last report
        {"driver": "GV20", "value": 0, "uom": 45},
    ]

    def __init__(self, poly, address, name):
        super().__init__(poly, dropCtrlAddress, address, name)
        self.controller = self.poly.getNode(self.primary)
        #self.cmd_topic = device["cmd_topic"]

    def updateInfo(self, payload, topic: str):
        try:
            data = json.loads(payload)
        except Exception as ex:
            LOGGER.error(
                "Failed to parse MQTT Payload as Json: {} {}".format(ex, payload)
            )
            return False

        try:
            if "leak" in data:
                self.setDriver("ST", data["leak"], 25)
            if "curFlow" in data:
                self.setDriver("WATERF", data["curFlow"], 143)
            if "peakFlow" in data:
                self.setDriver("GV2", data["peakFlow"], 143)
            if "usedToday" in data:
                self.setDriver("WVOL", data["usedToday"], 69)
            if "avgUsed" in data:
                self.setDriver("GV3", data["avgUsed"], 69)
            if "psi" in data:
                self.setDriver("WATERP", data["psi"], 138)
            if "psiLow" in data:
                self.setDriver("GV4", data["psiLow"], 138)
            if "psiHigh" in data:
                self.setDriver("GV5", data["psiHigh"], 138)
            if "water" in data:
                if data["water"] == 1:
                    self.setDriver("GV6", 100, 78)
                else:
                    self.setDriver("GV6", data["water"], 78)
                self._mirror_water(self.getDriver("GV6"))
            if "bypass" in data:
                if data["bypass"] == 1:
                    self.setDriver("GV7", 100, 78)
                else:
                    self.setDriver("GV7", data["bypass"], 78)
            if "pMode" in data:
                val = data["pMode"]
                index = 0
                if val == "away":
                    index = 1
                elif val == "schedule":
                    index = 2
                self.setDriver("GV8", index, 25)
            if "battery" in data:
                self.setDriver("BATLVL", data["battery"], 51)
            if "notif" in data:
                self.setDriver("GV9", data["notif"], 25)

        except Exception as ex:
            LOGGER.error("Failed to update hub info{}".format(ex))


    

    def _mirror_water(self, value):
        """The hub and its Protection Valve show the same water state: when the hub reports it, the valve node shows it too."""
        try:
            if value is None:
                return
            for addr, node in list(self.poly.getNodes().items()):
                if isinstance(node, DropPV) and addr.startswith(self.address):
                    node.setDriver("GV6", value, 78)
        except Exception as ex:
            LOGGER.error("Failed to mirror the water state to the valve: {}".format(ex))

    def addEndNode(self, devType:str, devAddr:str, devName:str):
        if devType == None:
            return None
        try:
            endDeviceAddress=self.address+devAddr
            devNode = self.poly.getNode(endDeviceAddress)
            if devNode != None:
                if devType == "filt" and devNode.id == "DROPSOFT":
                    LOGGER.warning("{} is a filter: removing softener-only fields".format(devNode.name))
                    devNode=DropFilter(self.poly, self.controller, endDeviceAddress, devNode.name)
                    self.poly.addNode(devNode)
                return devNode

            if devType == "soft":
                devNode=DropSoftener(self.poly, self.controller, endDeviceAddress, devName)
            elif devType == "filt":
                devNode=DropFilter(self.poly, self.controller, endDeviceAddress, devName)
            elif devType == "salt":
                devNode=DropSalt(self.poly, self.controller, endDeviceAddress, devName)
            elif devType == "pv":
                devNode=DropPV(self.poly, self.controller, endDeviceAddress, devName)
            elif devType == "pc":
                devNode=DropPC(self.poly, self.controller, endDeviceAddress, devName)
            elif devType == "leak":
                devNode=DropLeakDetector(self.poly, self.controller, endDeviceAddress, devName)
            elif devType == "ro":
                devNode=DropRO(self.poly, self.controller, endDeviceAddress, devName)
            elif devType == "alrt":
                devNode=DropAlert(self.poly, self.controller, endDeviceAddress, devName)

            if devNode == None:
                LOGGER.error("failed adding node since devType {} is unknown".format(devType))
                return
            devNode.name = self.poly.getValidName(devNode.name)
            self.poly.addNode(devNode)
            return devNode
        except Exception as ex:
            LOGGER.error("failed creating {} node".format(devType))

    def water(self, command):
        try:
            query = str(command['query']).replace("'","\"")
            jparam=json.loads(query)
            val=int(jparam['WCTRL.uom78'])/100
            address=command['address']
            devAddress=deviceAddressMap.getDevice(address)
            if devAddress == None:
                LOGGER.debug("couldn't find device for address {}".format(address))
                return
            LOGGER.debug("setting water to {} for {}".format(val, devAddress))
            topic="drop_connect/{}/cmd/255".format(devAddress)
            msg=json.dumps(({"water":int(val)}))
            self.controller.mqtt_pub(topic, msg) 
            #self.controller.mqtt_pub(self.cmd_topic, json.dumps({"state": "ON"}))
        except Exception as ex:
            LOGGER.error("failed setting water {}".format(ex))


    def bypass(self, command):
        try:
            query = str(command['query']).replace("'","\"")
            jparam=json.loads(query)
            val=int(jparam['BPCTRL.uom78'])/100
            address=command['address']
            devAddress=deviceAddressMap.getDevice(address)
            if devAddress == None:
                LOGGER.debug("couldn't find device for address {}".format(address))
                return
            LOGGER.debug("setting bypass to {} for {}".format(val, devAddress))
            topic="drop_connect/{}/cmd/255".format(devAddress)
            msg=json.dumps(({"bypass":int(val)}))
            self.controller.mqtt_pub(topic, msg) 
        except Exception as ex:
            LOGGER.error("failed setting bypass {}".format(ex))


    def pMode(self, command):
        try:
            query = str(command['query']).replace("'","\"")
            jparam=json.loads(query)
            val=int(jparam['PMCTRL.uom25'])
            address=command['address']
            devAddress=deviceAddressMap.getDevice(address)
            if devAddress == None:
                LOGGER.debug("couldn't find device for address {}".format(address))
                return
            param = "home"
            if val == 1:
                param = "away"
            elif val == 2:
                param = "schedule"
            LOGGER.debug("setting pmode to {} for {}".format(val, devAddress))
            topic="drop_connect/{}/cmd/255".format(devAddress)
            msg=json.dumps(({"pMode":param}))
            self.controller.mqtt_pub(topic, msg) 
        except Exception as ex:
            LOGGER.error("failed setting bypass {}".format(ex))


    def _check_limit(self, value):
        if value > 255:
            return 255
        elif value < 0:
            return 0
        else:
            return value

    def query(self, command=None):
        self.reportDrivers()

    commands = {"QUERY": query, "WATER": water, "BYPASS": bypass, "PMODE": pMode}

class DropSoftener(extras.SafeNode):
    id="DROPSOFT"

    drivers = [
        #minutes since last report
        {"driver": "GV20", "value": 0, "uom": 45},
        #current water flow
        {"driver": "ST", "value": 0, "uom": 143},
        #bypass on/off
        {"driver": "GV7", "value": 0, "uom": 78},
        #bat level
        {"driver": "BATLVL", "value": 0, "uom": 51},
        #capacity 
        {"driver": "WVOL", "value": 0, "uom": 69},
        #reserve capacity in use on/off
        {"driver": "GV2", "value": 0, "uom": 78},
    ]

    #controller = mqtt
    #primary = hub
    def __init__(self, poly, controller, address, name):
        super().__init__(poly, dropCtrlAddress, address, name)
        self.controller = controller 

    def updateInfo(self, payload, topic: str):
        try:
            data = json.loads(payload)
        except Exception as ex:
            LOGGER.error(
                "Failed to parse MQTT Payload as Json: {} {}".format(ex, payload)
            )
            return False

        try:
            if "curFlow" in data:
                self.setDriver("ST", data["curFlow"], 143)
            if "bypass" in data:
                if data["bypass"] == 1:
                    self.setDriver("GV7", 100, 78)
                else:
                    self.setDriver("GV7", data["bypass"], 78)
            if "battery" in data:
                self.setDriver("BATLVL", data["battery"], 51)
            if "capacity" in data:
                self.setDriver("WVOL", data["capacity"], 69)
            if "resInUse" in data:
                if data["resInUse"] == 1:
                    self.setDriver("GV2", 100, 78)
                else:
                    self.setDriver("GV2", data["resInUse"], 78)
        except Exception as ex:
            LOGGER.error("Failed to update softener info{}".format(ex))

    def bypass(self, command):
        try:
            query = str(command['query']).replace("'","\"")
            jparam=json.loads(query)
            val=int(jparam['BPCTRL.uom78'])/100
            address=command['address']
            if address == None:
                LOGGER.debug("address not available ...")
                return
            parts=deviceAddressMap.getHubAndEndDevice(address)
            if parts == None:
                LOGGER.debug("couldn't find device for address {}".format(address))
                return
            hub=parts[0]
            devAddress=parts[1]
            hubAddress = deviceAddressMap.getDevice(hub)
            if hubAddress == None or devAddress == None:
                LOGGER.debug("couldn't find hub for address {}".format(address))
                return
            LOGGER.debug("setting bypass to {} for {}:{}".format(val, hubAddress,devAddress))
            topic="drop_connect/{}/cmd/{}".format(hubAddress,devAddress)
            msg=json.dumps(({"bypass":int(val)}))
            self.controller.mqtt_pub(topic, msg) 
        except Exception as ex:
            LOGGER.error("failed setting bypass {}".format(ex))


    def query(self, command=None):
        self.reportDrivers()

    commands = {"QUERY": query, "BYPASS": bypass, "SERVICED": extras.serviced}

class DropFilter(extras.SafeNode):
    id="DROPFILT"

    drivers = [
        #minutes since last report
        {"driver": "GV20", "value": 0, "uom": 45},
        #current water flow
        {"driver": "ST", "value": 0, "uom": 143},
        #bypass on/off
        {"driver": "GV7", "value": 0, "uom": 78},
        #bat level
        {"driver": "BATLVL", "value": 0, "uom": 51},
    ]

    #controller = mqtt
    #primary = hub
    def __init__(self, poly, controller, address, name):
        super().__init__(poly, dropCtrlAddress, address, name)
        self.controller = controller 

    def updateInfo(self, payload, topic: str):
        try:
            data = json.loads(payload)
        except Exception as ex:
            LOGGER.error(
                "Failed to parse MQTT Payload as Json: {} {}".format(ex, payload)
            )
            return False

        try:
            if "curFlow" in data:
                self.setDriver("ST", data["curFlow"], 143)
            if "bypass" in data:
                if data["bypass"] == 1:
                    self.setDriver("GV7", 100, 78)
                else:
                    self.setDriver("GV7", data["bypass"], 78)
            if "battery" in data:
                self.setDriver("BATLVL", data["battery"], 51)
        except Exception as ex:
            LOGGER.error("Failed to update softener info{}".format(ex))

    def bypass(self, command):
        try:
            query = str(command['query']).replace("'","\"")
            jparam=json.loads(query)
            val=int(jparam['BPCTRL.uom78'])/100
            address=command['address']
            if address == None:
                LOGGER.debug("address not available ...")
                return
            parts=deviceAddressMap.getHubAndEndDevice(address)
            if parts == None:
                LOGGER.debug("couldn't find device for address {}".format(address))
                return
            hub=parts[0]
            devAddress=parts[1]
            hubAddress = deviceAddressMap.getDevice(hub)
            if hubAddress == None or devAddress == None:
                LOGGER.debug("couldn't find hub for address {}".format(address))
                return
            LOGGER.debug("setting bypass to {} for {}:{}".format(val, hubAddress,devAddress))
            topic="drop_connect/{}/cmd/{}".format(hubAddress,devAddress)
            msg=json.dumps(({"bypass":int(val)}))
            self.controller.mqtt_pub(topic, msg) 
        except Exception as ex:
            LOGGER.error("failed setting bypass {}".format(ex))

    def query(self, command=None):
        self.reportDrivers()

    commands = {"QUERY": query, "BYPASS": bypass, "SERVICED": extras.serviced}

class DropSalt(extras.SafeNode):
    id="DROPSALT"

    drivers = [
        #minutes since last report
        {"driver": "GV20", "value": 0, "uom": 45},
        #salt level 1=low, 0=normal
        {"driver": "ST", "value": 0, "uom": 25},
    ]

    #controller = mqtt
    #primary = hub
    def __init__(self, poly, controller, address, name):
        super().__init__(poly, dropCtrlAddress, address, name)
        self.controller = controller 

    def updateInfo(self, payload, topic: str):
        try:
            data = json.loads(payload)
        except Exception as ex:
            LOGGER.error(
                "Failed to parse MQTT Payload as Json: {} {}".format(ex, payload)
            )
            return False

        try:
            if "salt" in data:
                self.setDriver("ST", data["salt"], 25)
        except Exception as ex:
            LOGGER.error("Failed to update softener info{}".format(ex))

    def query(self, command=None):
        self.reportDrivers()

    commands = {"QUERY": query}

class DropPV(extras.SafeNode):
    id="DROPPV"

    drivers = [
        #minutes since last report
        {"driver": "GV20", "value": 0, "uom": 45},
        #leak detectd
        {"driver": "ST", "value": 0, "uom": 25},
        #current water flow
        {"driver": "WATERF", "value": 0, "uom": 143},
        #water on/off: no value until the hub reports it (the valve follows the hub)
        {"driver": "GV6", "value": None, "uom": 78},
        #bat level
        {"driver": "BATLVL", "value": 0, "uom": 51},
        #current system pressure
        {"driver": "WATERP", "value": 0, "uom": 138},
        #temperature
        {"driver": "WATERT", "value": 0, "uom": 17},
    ]

    #controller = mqtt
    #primary = hub
    def __init__(self, poly, controller, address, name):
        super().__init__(poly, dropCtrlAddress, address, name)
        self.controller = controller 

    def updateInfo(self, payload, topic: str):
        try:
            data = json.loads(payload)
        except Exception as ex:
            LOGGER.error(
                "Failed to parse MQTT Payload as Json: {} {}".format(ex, payload)
            )
            return False

        try:
            if "leak" in data:
                self.setDriver("ST", data["leak"], 25)
            if "curFlow" in data:
                self.setDriver("WATERF", data["curFlow"], 143)
            # the water on/off state of the valve comes from the hub (see DropHub._mirror_water),
            # so the two nodes can never disagree or flip each other
            if "battery" in data:
                self.setDriver("BATLVL", data["battery"], 51)
            if "psi" in data:
                self.setDriver("WATERP", data["psi"], 138)
            if "temp" in data:
                self.setDriver("WATERT", data["temp"], 17)

        except Exception as ex:
            LOGGER.error("Failed to update pv info{}".format(ex))

    def water(self, command):
        """Turn the water on or off. This is sent to the hub, exactly like the hub node's own Water command,
        so the valve and the hub always act together."""
        try:
            query = str(command['query']).replace("'","\"")
            jparam=json.loads(query)
            val=int(jparam['WCTRL.uom78'])/100
            address=command['address']
            if address == None:
                LOGGER.debug("address not available ...")
                return
            parts=deviceAddressMap.getHubAndEndDevice(address)
            if parts == None:
                LOGGER.debug("couldn't find device for address {}".format(address))
                return
            hubAddress = deviceAddressMap.getDevice(parts[0])
            if hubAddress == None:
                LOGGER.debug("couldn't find hub for address {}".format(address))
                return
            LOGGER.debug("setting water to {} through hub {}".format(val, hubAddress))
            topic="drop_connect/{}/cmd/255".format(hubAddress)
            msg=json.dumps(({"water":int(val)}))
            self.controller.mqtt_pub(topic, msg)
        except Exception as ex:
            LOGGER.error("failed setting water {}".format(ex))


    def query(self, command=None):
        self.reportDrivers()

    commands = {"QUERY": query, "WATER": water}

class DropPC(extras.SafeNode):
    id="DROPPC"

    drivers = [
        #minutes since last report
        {"driver": "GV20", "value": 0, "uom": 45},
        #leak detectd
        {"driver": "ST", "value": 0, "uom": 25},
        #current water flow
        {"driver": "WATERF", "value": 0, "uom": 143},
        #current system pressure
        {"driver": "WATERP", "value": 0, "uom": 138},
        #pump status on/off 1= running, 0 = off
        {"driver": "GV2", "value": 0, "uom": 25},
        #temperature
        {"driver": "WATERT", "value": 0, "uom": 17},
    ]

    #controller = mqtt
    #primary = hub
    def __init__(self, poly, controller, address, name):
        super().__init__(poly, dropCtrlAddress, address, name)
        self.controller = controller 

    def updateInfo(self, payload, topic: str):
        try:
            data = json.loads(payload)
        except Exception as ex:
            LOGGER.error(
                "Failed to parse MQTT Payload as Json: {} {}".format(ex, payload)
            )
            return False

        try:
            if "leak" in data:
                self.setDriver("ST", data["leak"], 25)
            if "curFlow" in data:
                self.setDriver("WATERF", data["curFlow"], 143)
            if "pump" in data:
                self.setDriver("GV2", 1 if data["pump"] else 0, 25)
            if "psi" in data:
                self.setDriver("WATERP", data["psi"], 138)
            if "temp" in data:
                self.setDriver("WATERT", data["temp"], 17)

        except Exception as ex:
            LOGGER.error("Failed to update pump controller info{}".format(ex))
    

    def query(self, command=None):
        self.reportDrivers()

    commands = {"QUERY": query}

class DropLeakDetector(extras.SafeNode):
    id="DROPLEAK"

    drivers = [
        #minutes since last report
        {"driver": "GV20", "value": 0, "uom": 45},
        #leak detectd
        {"driver": "ST", "value": 0, "uom": 25},
        #bat level
        {"driver": "BATLVL", "value": 0, "uom": 51},
        #current water flow
        #temperature
        {"driver": "WATERT", "value": 0, "uom": 17},
    ]

    #controller = mqtt
    #primary = hub
    def __init__(self, poly, controller, address, name):
        super().__init__(poly, dropCtrlAddress, address, name)
        self.controller = controller 

    def updateInfo(self, payload, topic: str):
        try:
            data = json.loads(payload)
        except Exception as ex:
            LOGGER.error(
                "Failed to parse MQTT Payload as Json: {} {}".format(ex, payload)
            )
            return False

        try:
            if "leak" in data:
                self.setDriver("ST", data["leak"], 25)
            if "battery" in data:
                self.setDriver("BATLVL", data["battery"], 51)
            if "temp" in data:
                self.setDriver("WATERT", data["temp"], 17)

        except Exception as ex:
            LOGGER.error("Failed to update leak detector info {}".format(ex))
    

    def query(self, command=None):
        self.reportDrivers()

    commands = {"QUERY": query}

class DropRO(extras.SafeNode):
    id="DROPRO"

    drivers = [
        #minutes since last report
        {"driver": "GV20", "value": 0, "uom": 45},
        #leak detectd
        {"driver": "ST", "value": 0, "uom": 25},
        #Inlet water TDS in PPM  (part/million)
        {"driver": "GV1", "value": 0, "uom": 54},
        #Outlet water TDS in PPM  (part/million)
        {"driver": "GV2", "value": 0, "uom": 54},
        #Cartdige #1 life remaining in %
        {"driver": "GV3", "value": 0, "uom": 51},
        #Cartdige #2 life remaining in %
        {"driver": "GV4", "value": 0, "uom": 51},
        #Cartdige #3 life remaining in %
        {"driver": "GV5", "value": 0, "uom": 51},
    ]

    #controller = mqtt
    #primary = hub
    def __init__(self, poly, controller, address, name):
        super().__init__(poly, dropCtrlAddress, address, name)
        self.controller = controller 

    def updateInfo(self, payload, topic: str):
        try:
            data = json.loads(payload)
        except Exception as ex:
            LOGGER.error(
                "Failed to parse MQTT Payload as Json: {} {}".format(ex, payload)
            )
            return False

        try:
            if "leak" in data:
                self.setDriver("ST", data["leak"], 25)
            if "tdsIn" in data:
                self.setDriver("GV1", data["tdsIn"], 54)
            if "tdsOut" in data:
                self.setDriver("GV2", data["tdsOut"], 54)
            if "cart1" in data:
                self.setDriver("GV3", data["cart1"], 51)
            if "cart2" in data:
                self.setDriver("GV4", data["cart2"], 51)
            if "cart3" in data:
                self.setDriver("GV5", data["cart3"], 51)

        except Exception as ex:
            LOGGER.error("Failed to update RO info {}".format(ex))
    

    def query(self, command=None):
        self.reportDrivers()

    commands = {"QUERY": query, "SERVICED": extras.serviced}

class DropAlert(extras.SafeNode):
    id="DROPALRT"
    drivers = [
        #minutes since last report
        {"driver": "GV20", "value": 0, "uom": 45},
        #Input State
        {"driver": "ST", "value": 0, "uom": 25},
        #bat level
        {"driver": "BATLVL", "value": 0, "uom": 51},
        #temperature
        {"driver": "GV1", "value": 0, "uom": 17},
        #Power Lost
        {"driver": "GV2", "value": 0, "uom": 25},
    ]

    #controller = mqtt
    #primary = hub
    def __init__(self, poly, controller, address, name):
        super().__init__(poly, dropCtrlAddress, address, name)
        self.controller = controller 

    def updateInfo(self, payload, topic: str):
        try:
            data = json.loads(payload)
        except Exception as ex:
            LOGGER.error(
                "Failed to parse MQTT Payload as Json: {} {}".format(ex, payload)
            )
            return False

        try:
            if "sens" in data:
                self.setDriver("ST", data["sens"], 25)
            if "battery" in data:
                self.setDriver("BATLVL", data["battery"], 51)
            if "temp" in data:
                self.setDriver("GV1", data["temp"], 17)
            if "pwrOff" in data:
                self.setDriver("GV2", data["pwrOff"], 25)


        except Exception as ex:
            LOGGER.error("Failed to update Alert info {}".format(ex))
    
    def query(self, command=None):
        self.reportDrivers()

    commands = {"QUERY": query}

# calculated values added to the device classes
for _cls in (Controller, DropSoftener, DropFilter, DropSalt, DropLeakDetector, DropRO, DropPC, DropAlert):
    _cls.drivers = _cls.drivers + extras.DRIVERS.get(_cls.id, [])

def keep_new_drivers(self, drivers):
    """eisy hands back the fields it has saved for a device; keep the ones added by an update."""
    saved = {d['driver'] for d in drivers}
    self.drivers = deepcopy(drivers) + [deepcopy(d) for d in type(self).drivers if d['driver'] not in saved]

for _cls in (Controller, DropHub, DropSoftener, DropFilter, DropSalt, DropPV, DropPC, DropLeakDetector,
             DropRO, DropAlert) + extras.CLASSES:
    _cls.updateDrivers = keep_new_drivers

# eisy takes device definitions as profile.json; older systems use the profile folder
profileSent = False

def sendProfile(poly) -> bool:
    try:
        with open('./profile.json', 'r') as f:
            response = poly.updateJsonProfile(json.load(f), {"waitResponse": True})
        if isinstance(response, dict) and response.get('error'):
            # the eisy answered but refused the definitions: say so instead of "sent"
            LOGGER.error("Drop {} device definitions were REJECTED by the eisy: {}".format(version.ud_plugin_version, response))
            return False
        LOGGER.warning("Drop {} device definitions sent: {}".format(version.ud_plugin_version, response))
        return True
    except Exception as ex:
        LOGGER.error("Could not send device definitions: {}".format(ex))
        return False

if __name__ == "__main__":
    try:
        polyglot = udi_interface.Interface([])
        polyglot.start(version.ud_plugin_version)
        profileSent = sendProfile(polyglot)
        Controller(polyglot)
        polyglot.runForever()
    except (KeyboardInterrupt, SystemExit):
        sys.exit(0)
