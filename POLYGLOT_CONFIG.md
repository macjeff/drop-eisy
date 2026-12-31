## Drop 2.5.1

Fixed a start-up glitch: after an eisy restart the water valve could briefly show Off before the Drop hub reported. It now shows nothing until the hub reports.
Now supports UD Mobile and Alexa direct alerts (requires the Alexa Devices plugin): see Phone alerts and Alexa alerts at the end.

**Turn on MQTT in the Drop app and then restart the Drop Hub once before using.** Drop shows this as a notice in eisy-ui until it has been done: Drop app | System | Advanced | Configure MQTT (your eisy's IP address, port 1884, any user name and password), then the hub menu (...) | Restart Hub.

The Protection Valve now turns the water on and off, and the hub and valve always show the same water state (2.0.9, 2.0.10).
Fixed device maps for control (2.0.7).

Softener regeneration (run tonight / run now) is not supported from eisy: the Drop's published interface has no such command. Keep using the Drop app for that.

### Connect your Drop system (one time)
1. Find your eisy's IP address (your router's device list, or the address you type to open eisy-ui). Reserve it in your router so it never changes.
2. In the Drop app (or Drop on the web) open **System | Advanced | Configure MQTT**. Enter the eisy's IP address and port **1884**. Any user name and password will do.
3. Restart this plugin.
4. Make each Hub announce its devices: in the Drop app or web go to **System | Advanced**, open the menu (...) on each Hub and choose **Restart Hub**. Unplugging the Hub for 10 seconds does the same. Do this after updating from 1.x too. You only need to do it once: the plugin remembers your devices after that.

### Settings (Custom Parameters)
They are added for you. Change a value, then press **Save Changes**.

- **water_cost**: your price per 1,000 gallons, used for the cost fields. 0 shows $0.00. Add your sewer price if it is charged by water used. If your bill is per 100 cubic feet (CCF), divide that price by 0.748.
- **run_alarm_minutes**: minutes of non-stop water flow before *Running Too Long* turns on. Default 30. 0 turns the alarm off.
- **low_pressure**: PSI below which *Low Pressure* turns on. Default 40.
- **overnight_start** and **overnight_end**: hours (0-23) counted as overnight use. Default 1 and 5.
- **freeze_temp**: degrees F at or below which a leak detector shows *Freeze Warning*. Default 38.
- **cartridge_warn**: percent left at which a reverse osmosis filter shows *Replace Cartridge*. Default 10.
- **low_battery**: percent at or below which a battery counts as low. Default 20.
- **stale_hours**: hours without a report before a device counts as not reporting. Default 24.
- **salt_stale_hours**: the same for the salt sensor, which only reports when its salt level changes. Default 720 (30 days).
- **overnight_limit**: gallons used overnight that turn on *Possible Slow Leak*. Default 30. 0 turns it off. It is judged after the overnight hours end, and only when water ran in every one of those hours, so a softener regeneration or filter backwash does not set it off.
- **high_use_percent**: *High Use Today* turns on when today reaches this percent of your 30-day average. Default 150. 0 turns it off.
- **away_limit**: gallons used in Away mode that turn on *Water Used While Away*. Default 10. 0 turns it off.
- **auto_shutoff_minutes**: shuts the water OFF after this many minutes of non-stop flow. Default 0, which never shuts it off. Think about irrigation, pool filling and softener cycles before you set it. You turn the water back on yourself.
- **service_interval_days**: days between services. Default 365.
- **Service date - (device name)**: the last service date of one device, like 2026-08-01. A line is added for each device that needs yearly service.

The Configuration page also has a checkbox, **I have a UV filter**. Check it and save to add the *UV Filter* device; uncheck it to remove the device. It is off by default.

### What you get
- **Drop** (controller): Active Leaks, Low Batteries, Devices Not Reporting, Lowest Battery and which device, Silent Device, Last Leak Device, Days Since Last Leak, Items Needing Attention.
- **Hub**: leak, flow, pressure, water used, water on/off, bypass, protect mode, Minutes Water Running, Water Used Yesterday.
- **Water Use**: this week, this month, last month, this year, cost today / yesterday / this month, today compared with average, overnight use, longest run today, minutes since water ran, used while Away, projected use and cost this month, 7-day daily average, highest day.
- **Water Watch**: Running Too Long (also sends On / Off), Low Pressure, lowest and highest pressure in 7 days, Possible Slow Leak, High Use Today, Water Used While Away, automatic shutoffs.
- **Water History**: January through December, this year, last year, monthly average, highest month, cost this year and last year.
- **Service reminders**: on each filter, the softener, reverse osmosis filter and UV Filter: last service date, days since, days until due and Service Due (sends On). Press **Mark Serviced Today** (on the UV Filter, **Bulb Changed Today**) after a service and the date updates itself.
- **UV Filter**: shows On, the date the bulb was last changed, the next change date and Bulb Change Due. Press **Bulb Changed Today** after changing it. Drop does not report a UV light, so this cannot tell you if the lamp fails.
- **Softener**: capacity, days since and gallons since regeneration, regenerations this month, days of capacity left.
- **Salt Sensor**: salt level, days since salt was added, days salt has been low.
- **Alert sensor** (sump): input, temperature, power lost, power outages, minutes without power, days since and number of times triggered.
- **Leak detector**: leak, temperature, Freeze Warning. **Reverse osmosis**: TDS, cartridge life, Replace Cartridge, percent of TDS removed. **Pump controller**: pump, cycles and run minutes today, Short Cycling.

### Yearly service reminders
Filters, the water softener and the UV bulb need service once a year. eisy reminds you from the date saved for **each device**, and cannot tell that you did the work, so **click the button on that device when service is done**.

**Starting out.** You do not tell the plugin what you own. After Drop finds your equipment, the Configuration page gets one line for each device that needs service, for example *Service date - Aeration Filter*. Check **I have a UV filter** to get *Service date - UV Filter*. Then either:
- type the date it was last serviced, like 2026-08-01, and save; or
- if you do not know the date, leave it blank and press the button the next time you service it.

**Where to type a date:** in eisy-ui open this plugin, then **Configuration**. In the list of Custom Parameters find *Service date - (the device)*, type the date as year-month-day, and press **Save Changes**. Devices serviced on different days simply get different dates.

**When it is due,** eisy shows a notice for this plugin, the device shows Service Due and it sends On (use that in a program for a push or email).

| Device | Button to click when done |
|---|---|
| Each filter, softener, reverse osmosis filter | **Mark Serviced Today** |
| UV Filter | **Bulb Changed Today** |

The button saves today's date in that device's line, clears the warning and starts the next year. Each device keeps its own date. Valves, sensors and pumps need no service and have no reminder.

### Good to know
- Totals and counts start the day you install this version. Earlier history is not available.
- **-1** in a "Days Since" or "Minutes Since" field means it has not happened since you installed.
- A service date of **0** or *Not set* means no last service date has been entered for that device.
- *Running Too Long* is a warning. To shut the water off, make a program that does it.

## Phone alerts (UD Mobile)

Supports direct UD Mobile alerts, with no program to write: leaks, running too long, low pressure, possible slow leak, high use, water used while away, sump or alert sensor input, power lost, salt low, freeze warning, pump short cycling, service due, low batteries and devices not reporting. Off until you turn them on.

1. On your phone, install the UD Mobile app, sign in to this eisy and allow notifications.
2. In this plugin's Configuration, add a custom parameter named `phone_alerts` with the value `yes`, and Save.
3. Optional: to alert one UD Mobile group only, add `alert_group` with the group's name exactly as UD Mobile shows it.
4. Optional: add `alert_skip` with the alerts you do not want, separated by commas: leak, sensor input, power, salt, running water, pressure, slow leak, water use, away water, pump, freeze, service, bulb change, cartridge, low batteries, devices not reporting.
5. Reload the eisy page, open the Drop controller node and press **Send Test Alert**.

## Alexa alerts

Supports Alexa alerts (requires the Alexa Devices plugin): your Echo or speaker group says the same alerts. Off until you turn them on.

1. Install **Alexa Devices**, version 2.2 or newer (2.1 works with Echo numbers only), from the eisy plugin store, and sign it in to Amazon. Page: https://github.com/macjeff/alexa-devices-eisy Forum: https://forum.universal-devices.com/topic/47873-alexa-devices-21-speaks-for-other-plugins/
2. In this plugin's Configuration, add `alexa_alerts` with the value `yes`, and Save.
3. Choose the Echo (optional): see **Pick which Echo speaks** below. Leave `alexa_device` empty and every Echo speaks.
4. Optional: `alexa_message` for your own wording, with {what} where the alert goes. Start it with `[announce]` for a chime.
5. Press **Send Test Alert**. The Echo says it within a few seconds.

- **alexa_device**: which Echo or speaker group speaks. Leave it empty and every Echo speaks. To use one, type its **name** (for example `Kitchen`) or its **number** (for example `5`). Capitals, spaces and apostrophes do not matter: `Jeffs office` finds Jeff's office. Names need Alexa Devices 2.2 or newer. See "Pick which Echo speaks" below for how to find the name and the number.

### Pick which Echo speaks

By default every Echo speaks. To use just one:

1. In eisy-ui, open the **Alexa Devices** plugin and click its **Announcements** node.
2. Press **Set Target**. The list shows every Echo and speaker group with its number, like **Kitchen (5)** or **Jeffs office (11)**. Do not choose one; just read it and close the list.
3. Open this plugin's **Configuration** page, add the setting **alexa_device**, and type the name (`Kitchen`) or the number (`5`). Press **Save**.
4. Press **Send Test Alert** on this plugin's controller node and listen. The Echo you picked should speak.

Good to know:
- A name or a number both work. Names are easier to read; numbers are shorter.
- If two Echos have similar names, type the whole name. A name that fits two Echos is refused, and the log says so.
- If the name matches no Echo, nothing is spoken and the log says "no Echo called ...". Check the spelling against the Set Target list.
- Speaker groups work too, so one group can reach many Echos.
- If you ever delete and reinstall Alexa Devices, names keep working, but numbers might change. Check the Set Target list again.
- To pick the Echo for one message only, start `alexa_message` with `[device Kitchen]` or `[device 5]`. Start it with `[announce]` for the announcement chime. You can use both: `[device Kitchen] [announce] Heads up. {what}`.

`alert_skip` applies to both. Alerts are checked once a minute, starting a few minutes after the plugin starts. They are extra notice only: keep the Drop app's own alerts on.

## Plugin notices

The messages this plugin shows on its own page about a problem (a failed sign-in, a lost connection and the like) can also alert you. Each is a separate setting, off until you add it: add a custom parameter named `Alert on plugin problem to UD Mobile` with the value `yes`, and/or one named `Alert on plugin problem to Alexa` with the value `yes`, then Save. Optional: `notice_group` sends the UD Mobile ones to another group than `alert_group`. Each problem is sent once, when it first appears. Alexa speaks on the Echo or speaker group set in `alexa_device` (empty or 0 is All Devices) and needs the Alexa Devices plugin.
