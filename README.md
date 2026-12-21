<p align="center">
  <img src="https://raw.githubusercontent.com/eman/ha_nwp500/main/images/banner.png" alt="Navien NWP500 Home Assistant Integration" width="100%">
</p>

[![GitHub Release](https://img.shields.io/github/v/release/eman/ha_nwp500)](https://github.com/eman/ha_nwp500/releases/latest)
[![CI](https://github.com/eman/ha_nwp500/actions/workflows/ci.yml/badge.svg)](https://github.com/eman/ha_nwp500/actions/workflows/ci.yml)
[![Coverage](https://img.shields.io/badge/coverage-80%25-yellowgreen)](#)
[![Marketplace](https://img.shields.io/badge/Marketplace-Listed-41BDF5.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=eman&repository=ha_nwp500&category=integration)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.11.0%2B-41BDF5)](https://www.home-assistant.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/eman/ha_nwp500/blob/main/LICENSE)
[![Code style: black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)

A Home Assistant custom integration for Navien NWP500 Heat Pump Water Heaters. Connects to the Navien cloud API and subscribes to MQTT for real-time updates.

## Table of Contents

- [Features](#features)
- [Installation](#installation)
- [Configuration](#configuration)
- [Usage Guide](#usage-guide)
  - [Operation Modes](#operation-modes)
  - [Sensors & Entities](#sensors--entities)
  - [Reservation Scheduling](#reservation-scheduling)
  - [Time of Use, Demand Response and Recirculation](#time-of-use-demand-response-and-recirculation)
  - [Events](#events)
  - [Energy Usage Report](#energy-usage-report)
  - [Maintenance Services](#maintenance-services)
  - [Hot Water Simulator](#hot-water-simulator)
- [Automation Examples](#automation-examples)
- [Library Version](#library-version)
- [License](#license)

## Features

- **Temperature & mode control** — Set target temperature, switch operation modes, and toggle power.
- **Live status** — Current water temp, power draw, and device state updated via MQTT.
- **Energy tracking** — Live power draw as a sensor, lifetime heat pump and heating
  element energy sensors for the Energy dashboard, plus an on-demand report of the
  device's own daily or monthly history, split heat pump vs. resistive element.
- **Lifetime counters** — Compressor, fan, element and pump run times and start
  counts, and fault event counts, from the installer diagnostics the NaviLink app
  shows only to installers.
- **Alerts** — Error codes, leak detection, and freeze/scald warnings via binary sensors.
- **Scheduling** — Recurring mode and temperature changes via the reservation service.
- **External control** — Optional, and off unless you turn it on. Lets a
  scheduler of your own publish a plan: when to change the heater's
  temperature and mode, and settings such as Vacation. The plan is written
  into the heater's own schedule, so the heater keeps following it if Home
  Assistant is down. See
  [docs/external-control.md](docs/external-control.md).
- **Hot water simulator** — Optional. Models the tank from what the heater
  reports: whether it is heating, when it comes to temperature, when the
  compressor next starts, the tank's temperatures over the next day (drawn
  by the tank forecast card), and the electricity it is likely to use. See
  [docs/simulator.md](docs/simulator.md).

## Installation

### Marketplace (Recommended)

1. In Home Assistant, go to **Settings** > **Marketplace**.
2. Search for "Navien NWP500".
3. Select it and choose **Download**.
4. Restart Home Assistant.

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=eman&repository=ha_nwp500&category=integration)

### Manual

1. Copy `custom_components/nwp500` to your `config/custom_components/` directory.
2. Restart Home Assistant.

### Or use this button

<p align="left">
  <a href="https://my.home-assistant.io/redirect/config_flow_start/?domain=nwp500">
    <img src="https://my.home-assistant.io/badges/config_flow_start.svg" alt="Add to Home Assistant" />
  </a>
</p>

## Configuration

1. Go to **Settings** > **Devices & Services** > **Add Integration**.
2. Search for "Navien NWP500".
3. Enter your **NaviLink** email and password.
4. That's all for monitoring and control. To add the
   [hot water simulator](#hot-water-simulator) or
   [external control](docs/external-control.md), open **Optional
   features** under the sign-in and turn either on; you can turn them on
   or off later in the integration's options.

## Usage Guide

### Operation Modes

| Mode        | HA Value      | Description                                              |
|-------------|---------------|----------------------------------------------------------|
| Heat Pump   | `heat_pump`   | Heat pump only — most efficient.                         |
| Energy Saver| `eco`         | Hybrid mode balancing efficiency and recovery time.      |
| High Demand | `high_demand` | Heat pump + electric elements — fastest recovery.        |
| Electric    | `electric`    | Electric elements only.                                  |

### Sensors & Entities

Most sensors are **disabled by default**. Enable them from the device page in Home Assistant.

| Category    | Entities                                                       | Enabled by Default |
|-------------|----------------------------------------------------------------|--------------------|
| Control     | Water Heater entity                                            | Yes                |
| Temperature | Tank & DHW temperatures                                        | Yes                |
| Power       | Current power & energy status                                  | Yes                |
| Fan         | Target & current fan RPM                                       | Yes                |
| Status      | Error codes & basic status                                     | Yes                |
| Energy      | Lifetime heat pump & heating element energy                    | Yes                |
| Diagnostics | Compressor temps, flow rates, refrigerant pressures            | No                 |
| Lifetime    | Run times, start counts, fault event counts, days installed    | No                 |
| Internal    | EEV steps, mixing rates, component status                      | No                 |
| Safety      | Leak detection, freeze protection, scald warnings              | No                 |

### Reservation Scheduling

Schedule recurring mode or temperature changes with the `nwp500.set_reservation` service.

```yaml
action: nwp500.set_reservation
target:
  device_id: your_device_id
data:
  enabled: true
  days: [Monday, Tuesday, Wednesday, Thursday, Friday]
  hour: 6
  minute: 30
  mode: high_demand
  temperature: 140
```

Every action acts on one water heater, named by `device_id` or `entity_id`,
under `data:` or as the action's `target:`.

The heater's whole list is the Reservation Schedule sensor's. The other
reservation actions:

- `nwp500.update_reservations` writes the whole list: `reservations`, each
  entry in the heater's own keys (`enable` 2 on or 1 off, `week` the day
  bits Sunday 128 to Saturday 2, `hour`, `min`, `mode` 1 Heat Pump,
  2 Electric, 3 Energy Saver, 4 High Demand or 5 Power Off, and `param`
  the setpoint in half degrees Celsius), and `enabled` for the schedule as
  a whole.
- `nwp500.clear_reservations` removes every entry.
- `nwp500.request_reservations` asks the heater for its list now, rather
  than at the next periodic read.

[External control](docs/external-control.md) programs this list from a
scheduler's plan instead.

### Time of Use, Demand Response and Recirculation

- `nwp500.configure_tou_schedule` writes the heater's time-of-use periods:
  `periods`, at most 16, each with `season` (the months, a bit each),
  `week` (the day bits, as above), `start_hour`, `start_minute`,
  `end_hour`, `end_minute`, `price_min`, `price_max` and `decimal_point`
  (prices are whole numbers with that many decimals), and `enabled`.
  `nwp500.request_tou_settings` reads them back. The TOU switch turns the
  schedule on and off.
- `nwp500.enable_demand_response` and `nwp500.disable_demand_response` set
  whether the heater takes part in its utility's demand response.
- `nwp500.set_recirculation_mode` sets a recirculation pump's mode: `1`
  Always On, `2` Weekly schedule, `3` Hot Button only, `4` Off.
  `nwp500.trigger_recirculation` runs the pump now, as the hot button does.

### Events

The integration fires these when the heater reports, for cards and
automations. Each carries the heater's `mac_address`.

| Event | When | Data |
|---|---|---|
| `nwp500_reservations_updated` | The heater reports its reservation list | `reservation_use`, `reservations` (the heater's entries) |
| `nwp500_recirculation_schedule_updated` | The heater reports its recirculation schedule | `reservation_use`, `reservations` |
| `nwp500_tou_updated` | The heater reports its time-of-use settings | `tou_data`, the heater's reply |

### Energy Usage Report

The device keeps its own daily energy totals, split between the heat pump
and the electric heating elements. Ask for them on demand with
`nwp500.get_energy_usage`; nothing is recorded, the report is returned to
the caller. Omit `year` and `months` for the current month.

```yaml
action: nwp500.get_energy_usage
target:
  device_id: your_device_id
data:
  year: 2026
  months: [7, 8]
response_variable: report
```

In the UI the months are a dropdown, so this is easier to reach from
**Developer Tools → Actions** than from YAML; the report is shown there as
the action's response.

The report carries the device's lifetime total (the device reports the
same `total` whatever period is asked for), then a per-month total and a
date-stamped day-by-day breakdown:

```yaml
mac_address: AA:BB:CC:DD:EE:FF
total:
  heat_pump_wh: 41200
  heat_element_wh: 6800
  total_wh: 48000
  total_kwh: 48.0
  heat_pump_percent: 85.8
  heat_pump_hours: 412
  heat_element_hours: 23
months:
  - year: 2026
    month: 7
    total: {...}
    days:
      - day: 1
        date: "2026-07-01"
        heat_pump_wh: 1400
        heat_element_wh: 0
        total_kwh: 1.4
        heat_pump_percent: 100.0
        ...
```

`heat_pump_percent` is the share that came from the heat pump; the
remainder is resistive element usage, which costs roughly three times as
much per unit of heat.

Ask for whole years instead to get one total per month, the way the
NaviLink app's usage screen does. `years` cannot be combined with `year`
or `months`.

```yaml
action: nwp500.get_energy_usage
target:
  device_id: your_device_id
data:
  years: [2025, 2026]
response_variable: report
```

```yaml
mac_address: AA:BB:CC:DD:EE:FF
lifetime_total: {...}
years:
  - year: 2026
    total: {...}
    months:
      - month: 1
        date: "2026-01"
        heat_pump_wh: 41200
        ...
```

### Maintenance Services

- `nwp500.reset_air_filter` restarts the air filter timer after cleaning.
- `nwp500.set_air_filter_life` sets the interval the air filter alarm counts
  toward: 0 (alarm off) or 1000-10000 evaporator-fan hours in steps of 500,
  the same choices the NaviLink app offers.
- `nwp500.reset_condenser_fault` clears a condenser fault once its cause has
  been dealt with. The app shows this only to installer accounts.
- `nwp500.set_vacation_duration` changes the vacation day count without
  entering vacation mode; `nwp500.set_vacation_days` enters it.

### Hot Water Simulator

Optional, and off unless you turn it on, at setup or later in the
integration's options. It runs the heater simulator from
[nwp500-python](https://github.com/eman/nwp500-python) inside Home
Assistant, from what the heater reports, and keeps these up to date:

What the tank holds now, from the heater's probes (and its replayed
layers, with a draw flow):

- **Hot water available**: the hot water the tank can deliver now.
- **Hot water for baths** and **Hot water for showers**: the whole baths,
  and the whole showers, that hot water is enough for, each on its own:
  the same water counted two ways, not added together. Above 0 baths, a bath is ready.

What the heater will do, walked forward from there:

- **Heating outlook**: heating now, will heat (within 24 hours), none in
  24 hours, or off.
- **Fully heated**: when the tank is next heated to its target: the
  setpoint, or inside a TOU period the heater's own, about 3.4 °F under
  it, where the heater stops a heat pump heating and the tank stays.
- **Next compressor start**: when the heat pump's compressor next starts,
  while it is off.
- **Electricity, next 24 hours**: the electricity it is likely to use.
- **Bath ready**: when the heater on its own has a bath's hot water
  ready, or, while it does, since when.

Every input beyond the heater is optional, and each adds what it measures:
sensors for the air and humidity beside the heater, a weather forecast
to project that air over the day, a cold water supply
probe, a sensor that is on while hot water is in use, the circulation
pump's speed, the household's hot water draw flow (with it, the library
replays the tank's layers from its history), each finished draw's volume
(with it, a calibration tells draws from heat loss), a bath's and a shower's
size, and the mixing
valve's temperature.

The **NWP500 Tank Forecast** card (`custom:nwp500-tank-card`), loaded
with the integration, draws the tank's upper and lower temperatures,
recorded and modelled: rising to temperature while it heats, falling
until the compressor starts while it stands.

Its actions return the library's answers on request without touching the
heater: `nwp500.simulate` (a simulation up to a week ahead, optionally
trying setpoint and mode changes), `nwp500.time_to_ready`,
`nwp500.next_recovery`, `nwp500.forecast` (when to start heating to be
ready by a time) and `nwp500.heater_profile`. Each can take a scenario
document, laid over the heater's or alone, which `nwp500.get_scenario`
returns to edit, so a planner can ask about plans the heater isn't running.
With `use_heater` off no heater is needed: another integration can model
any tank from a document alone.

Turning it on installs numpy, pandas and scipy if Home Assistant does not
already have them; with it off, none of them is installed or loaded, and
the integration works as it did before. Turning it off removes its sensors. The
answers come from physics, on parameters the library fits to your heater:
the integration hands nwp500-python's calibration the heater's history about
an hour after the simulator starts, then weekly, and when you press
**Calibrate simulator** or call `nwp500.calibrate_simulator`; the
**Simulator calibration** sensor says what was fitted. The history is the
recorder's at first, then the simulator's own record of the heater's
statuses, which it keeps for up to 60 days (about 20 MB a heater) so the
fit sees weeks without raising the recorder's retention. Until then it runs on the defaults for the tank's size. An
air temperature sensor beside the heater helps most. See
[docs/simulator.md](docs/simulator.md).

## Automation Examples

<details>
<summary>Solar Energy Dump</summary>

Switch to High Demand when you have surplus solar power.

```yaml
alias: "Water Heater - Solar Boost"
trigger:
  - platform: numeric_state
    entity_id: sensor.solar_export_power
    above: 1000
action:
  - action: water_heater.set_operation_mode
    target:
      entity_id: water_heater.navien_nwp500
    data:
      operation_mode: "high_demand"
  - action: water_heater.set_temperature
    target:
      entity_id: water_heater.navien_nwp500
    data:
      temperature: 140
```

</details>

<details>
<summary>Leak Detection Alert</summary>

> Enable `binary_sensor.navien_nwp500_water_leak_detected` from the device page first.

```yaml
alias: "Water Heater - Leak Alert"
trigger:
  - platform: state
    entity_id: binary_sensor.navien_nwp500_water_leak_detected
    to: "on"
action:
  - action: notify.mobile_app_phone
    data:
      message: "CRITICAL: Water leak detected at Water Heater!"
      data:
        push:
          sound:
            name: default
            critical: 1
            volume: 1.0
```

</details>

<details>
<summary>Vacation Mode</summary>

```yaml
alias: "Water Heater - Away Mode"
trigger:
  - platform: state
    entity_id: group.family
    to: "not_home"
action:
  - action: water_heater.set_operation_mode
    target:
      entity_id: water_heater.navien_nwp500
    data:
      operation_mode: "eco"
```

</details>

## Library Version

Uses **[nwp500-python v9.16.8](https://github.com/eman/nwp500-python/releases/tag/v9.16.8)**. See [CHANGELOG.md](CHANGELOG.md#library-dependency-nwp500-python) for version history.

## License

Released under the [MIT License](https://github.com/eman/ha_nwp500/blob/main/LICENSE).
