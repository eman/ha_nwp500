# Changelog

## [Unreleased]

## [0.24.0] - 2027-01-01

### Fixed

- **Updating no longer leaves the integration failing to import until a
  second restart.** Home Assistant installs this integration's
  requirements while it starts, after Home Assistant Cloud, which imports
  the AWS library awscrt (through botocore). When an update changed
  awscrt's version, as nwp500-python 9.14.4 does for installs on awscrt
  0.36.1, the integration imported a mix of the old and new awscrt and
  failed with `cannot import name 'ExponentialBackoffJitterMode' from
  'awscrt.io'`. It now sees the old awscrt before importing the library,
  sets up nothing, and raises a repair that restarts Home Assistant, after
  which it loads normally.
- **The integration's actions now check the caller's permissions.**
  Home Assistant refuses a read-only user its own water heater actions,
  but the integration's actions (schedules, TOU, vacation, demand
  response, the simulator and the rest) ran for any signed-in user. A
  user now needs control of the heater an action acts on, and of the
  entity it names; admins, ordinary users and automations are unaffected.
- **The simulator's actions refuse a tank of more than 48 layers.** A
  scenario document could set `params.tank.layers` to any count, and the
  walk's cost grows much faster than the count: 3000 layers kept one
  action running for over eight minutes, with every other simulator
  action waiting. The model's tank has 12.
- **Deleting a heater whose MAC address is blank no longer deletes the
  other heaters' simulator records.** Such a heater's record was kept in
  the folder that holds every heater's record, so removing it removed
  them all. It now has a folder of its own.
- **The log no longer names the Navien account or the heater's serial
  number.** A rejected sign-in was logged with the account's email, and
  each feature update with the controller's serial number, which
  diagnostics already leave out. The feature update lines are now debug
  messages.
- **External control no longer powers off a heater that is already off.**
  A plan received during its own `power_off` segment added another
  power-off entry to the heater, unless the segment's setpoint happened to
  be the heater's. A heater that is off keeps its own setpoint, so only
  its mode is now compared.

### Added

- **Circulation pump flow, a new simulator option.** Under Hot water
  use, beside the pump's speed: the flow the circulation pump reads
  while it runs. With it, a calibration measures the circulation's flow
  on the pump's runs over the last 14 days of history, in place of the
  library's default, and its report has a "Circulation's flow (gal/min)"
  line. Without it nothing changes.
- **Hot water draw volume, a new simulator option.** Under Hot water use:
  a sensor that updates once for each finished household draw, with the
  water delivered as its state and when the draw began in its
  `start_time` attribute. A calibration then fits the tank on those
  draws, so the cooling they cause isn't taken for heat loss. The
  simulator's own record keeps them for 61 days, as it does its other
  inputs. Without it nothing changes.

### Changed

- **Home Assistant starts without waiting for the heater's schedules and
  lifetime counters.** Set-up asked for the reservations, the
  time-of-use plan and the diagnostics one after another and waited for
  each reply, or for a timeout when one was lost. They are now read in
  the background right after set-up, so their sensors can be unknown for
  a few seconds after a start. With external control on, set-up still
  waits for the reservations, which it plans on; the simulator starts
  once the reads are done.
- **The simulator uses about 35 MB less memory until its first
  calibration after a start.** scipy is loaded when a calibration runs,
  once a week or when asked, instead of at every start.
- **Target fan RPM and Current fan RPM are enabled by default.** The
  simulator's calibration reads the target speed's history to tell which
  of the fan's two speeds each run was at. With the simulator on, setup
  also enables Target fan RPM where an earlier version registered it
  disabled; Current fan RPM stays as it is on an existing install, and
  can be enabled from the device page.
- **Library Dependency: nwp500-python**: Upgraded to 9.16.8. The hot
  water simulator's default heat pump map is refitted, with the fan's
  high speed below 59 °F of air, so a heater the simulator has not
  calibrated yet gets somewhat different recovery times and energy; a
  calibrated heater keeps its own. The simulator is also faster, with
  the same results: a busy three-day walk takes about a third of the
  time it did, and the time-to-ready, next-recovery and forecast answers
  about half or less. The release also brings security fixes, among them
  the limit of 48 tank layers above. A calibration now takes the fan's
  speed in each run from the heater's own report of it rather than from
  the air temperature, and fits the air temperature the fan runs high
  under; a target fan RPM stuck at one speed is not read, and a winter's
  history fits the cold air's heat step over the heat already fitted,
  from 5 cold climbs, instead of being refused. In a simulation, turning
  the heater on into heat pump mode now starts the compressor whenever
  the upper part of the tank is short of its target at all, as a
  setpoint change does; inside a TOU window it still takes more than
  4 °F short. A start the heater makes by itself is also placed better:
  a draw shortly after the upper part of the tank called for heat no
  longer delays it, which brings those starts up to 10 minutes earlier,
  and a start while the circulation pump runs comes up to a minute
  earlier. A simulation started from the two tank probes alone, without
  the heater's tank layers, now takes the water under the lower probe to
  be cool, so it no longer starts too warm: the hot water it says is
  available reads about 7 to 9 gallons lower on average. A calibration's
  tank fit takes about a third of the time with scipy 1.16 or later. Its
  other new simulator functions and options, among them 9.16.0's linear
  terms around a walk (`sim.linearize`), the prices 9.16.1 and 9.16.2
  put on compressor and element starts, 9.16.4's walk of several
  scenarios at once (`sim.simulate_many`) and 9.16.6's start of a
  running compressor's run (`sim.running_start`), are not used by the
  integration.

## [0.23.0] - 2026-12-07

### Fixed

- **External control no longer keeps its own lost entries as foreign
  (#312).** The feature knew which reservation entries were its own only
  from its working state, which drops an entry when a single read of the
  list lacks it (a late reply, a restart, a stored state that cannot be
  read). An entry dropped that way while still on the heater was then
  kept as `foreign`, as a person's would be, and fired every week. The
  feature now keeps a ledger of the entries it sends, stored apart and
  across restarts; a write never confirmed keeps its entries there for a
  day after a later write is confirmed, in case it still lands. An entry
  the ledger names that the feature no longer tracks is removed at the
  next write; the last write entity lists such entries in its new
  `orphans` attribute. Entries anything else wrote are still kept.
- **An entry reported deleted that is on the heater again is the
  feature's again,** if the plan in force still wants it. An out-of-date
  read, or a person switching the entry off and on, no longer leaves its
  segment `removed`: the report is withdrawn. A write that lands late is
  no longer taken for a person's deletions.
- **Entries already orphaned are removed once, on upgrading.** On a heater
  external control has written to, the first live read of the list after
  upgrading takes every entry it does not track that has the form all of
  its entries have (switched on, one weekday, a mode a plan can set) for
  one of its own, and removes it, logging each as a warning. A person's
  entry in that form is removed with them, whenever it was added; entries
  naming several weekdays, or switched off, are kept.

### Changed

- **Library Dependency: nwp500-python**: Upgraded to 9.14.3, which
  changes the hot water simulator only. Powering on into Heat Pump now
  starts the compressor when the lower zone is 3.6 °F or more below the
  setpoint, whatever the upper zone reads; a lower zone 2.0 to 3.6 °F
  below is marked `write_start_uncertain`.

## [0.22.2] - 2026-12-02

### Changed

- **Library Dependency: nwp500-python**: Upgraded to 9.14.2, which
  changes the hot water simulator only. A Power Off reservation entry or
  a Power Off mode write now turns the heater off partway through a
  walk, and the next entry or mode write turns it back on. Replays read
  Standby as Power Off, and keep a setting's first change even when it
  is more than 30 days old. A start more than 6.3 °F over the setpoint
  is marked `lower_trigger_held_uncertain`. New reasons:
  `powered_on_by_write` and `power_off_in_window_unobserved`. In the
  simulate action, a plan's Power Off segment powers the heater off and
  keeps the heater's setpoint, as its reservation entry does, rather
  than the segment's.

### Fixed

- **No deprecation warnings on Home Assistant 2026.12.** The integration
  uses Home Assistant's new `Undefined` sentinel in place of the
  deprecated `UNDEFINED` and `UndefinedType`.

## [0.22.1] - 2026-11-30

### Changed

- **Library Dependency: nwp500-python**: Upgraded to 9.14.1. A heater
  without a recirculation module leaves the recirculation fields out of
  its status and features; 9.14.0 failed to read those messages, so
  nothing populated on such a heater (#304). The integration shows a
  recirculation value the heater does not send as unknown.
- **Recirculation entities only on heaters with a recirculation module.**
  A heater that reports no module no longer gets the recirculation
  sensors, binary sensors, pump counters or schedule sensor, and the ones
  an earlier version created are removed. A heater whose features arrive
  after setup gets them once they do. The set recirculation mode and
  trigger recirculation actions refuse a heater without the module.

## [0.22.0] - 2026-11-20

### Added

- **External control declares what the heater accepts.** The capabilities
  entity gives the modes, the setpoint range and step (from the heater's
  own range) and each command's keys and value ranges. A plan with a
  setpoint outside the range is rejected as `setpoint_out_of_range`,
  rather than failing its write. `docs/external-control-protocol-1.md` is
  the reference a scheduler is written from, and
  `docs/external-control-scheduler-guide.md` walks through one.
- **The simulator simulates a plan.** `nwp500.simulate` takes `plan`, an
  external control plan document, checked as external control would
  check it: each segment takes effect when external control's entry for
  it would fire, and its commands are simulated, or named in the result's
  reasons where the library doesn't model them. `heater_profile` returns the library's facts
  about the heater, its own setpoint range among them, with a `revision`
  that changes when they do.
- **A heater gone from the account can be deleted**, with the simulator's
  record and calibration of it.
- **Icons for every entity and action.**
- **The simulator calibrates itself to your heater.** nwp500-python's
  calibration (`sim_calibrate.calibrate_changes`) fits the heater's
  tank (its losses and probes), heat pump heat and power to its history
  in Home Assistant's recorder; the integration reads that history, with the simulator's air,
  humidity, demand and circulation inputs, hands it to the library in a
  worker thread, keeps the parameters it returns per heater, and walks on
  them in place of the defaults for the tank's size. It runs about an
  hour after the simulator starts, then weekly, refining the kept
  parameters with the library's `keep_better`, and on request: a
  **Calibrate simulator** button and the `nwp500.calibrate_simulator`
  action, which returns the parameters and the library's report
  (`from_defaults` starts again). The **Simulator calibration** sensor
  says when, what the latest calibration fitted and what it kept, and
  why, and which terms are still on the defaults. Turning
  the simulator off removes the calibration.
- **The heater's own record, for the calibration.** The recorder keeps 10
  days by default, and the fit wants weeks. While the simulator runs, it
  records each heater's statuses as sent (the library's
  `status_history` format) and the changes of its input entities, a
  gzipped file a day under `.storage/nwp500/simulator_record/`, up to 60
  days (about 20 MB a heater). Once the record reaches back further than
  the recorder, the calibration reads it, through the library's
  `sim_calibrate.calibrate`. The sensor's `source` and `record_since`
  say which it read and where the record begins.
- **What the hot water is enough for.** Two simulator sensors, *Hot water
  for baths* and *Hot water for showers*, count the whole baths and the
  whole showers the tank's hot water is enough for now: each on its own,
  the same water counted two ways, not added together, each with its size in Home
  Assistant's volume unit. Above 0 baths, a bath is ready. A top-up of a
  filled bath is a fill like any other, so it counts as a bath; the bath
  is the library's 28.7 gal (109 L) unless set. The tank forecast card
  says it in words under its heading ("Hot water for 2 baths"), with
  when a bath will be ready if it isn't, and the path's websocket
  document carries it as `hot_water`.
- **Bath ready**, a timestamp: when the heater on its own
  has a bath's hot water ready, or, while it does, since when.
- **The simulator takes the mixing valve's temperature.** An optional
  setting per heater, in Home Assistant's temperature unit: what the
  heater's mixing valve delivers. With it, the library prices each
  delivered gallon at the valve, so a tank hotter than the valve reads
  more hot water, showers and baths. Without it, nothing changes: water is
  delivered at the tank's temperature.
- **When the tank comes to temperature, and when the compressor starts.**
  With the simulator on, a new sensor, Next compressor start, says
  when the heat pump's compressor next starts while it is off (unknown
  while it runs), with
  the start's cause and trigger.
- **The tank forecast card.** `custom:nwp500-tank-card`, loaded with the
  integration, draws the tank's upper and lower temperatures: recorded
  over the last hours, and modelled over the next day, with the setpoint,
  the modelled heating, and markers for when the tank comes to
  temperature and when the compressor next starts. It reads the model
  from two new websocket commands, `nwp500/simulator/path` and
  `nwp500/simulator/subscribe_path` (the path again with each
  simulation, across a reload, and an empty one when the simulator
  stops), which other cards can use too, for a user who can read the
  heater. A heating a mode change or a setpoint write stops short is not
  "at temperature": the path's `ready_at` is only for one that reaches
  its target, and its `fully_heated_at` is when a later heating finishes
  the job, which the card says and marks.
- **Fully heated takes back-to-back heatings as one.** In
  Electric the library ends the upper element at its target and starts
  the lower at once: the sensor said the tank was ready at the hand-over.
  It now says when the last of them ends, and the Heating outlook
  sensor's `energy_kwh` is theirs together.
- **Fully heated is the first heating that reaches its target.** One
  a mode change or a setpoint write stops short is not when the tank is
  heated: the sensor gives the end of a later heating within the day
  that gets there, and is unknown only when none does. Inside a TOU
  period the target is the heater's own: it stops a heat pump heating
  about 3.4 °F under the setpoint and the tank stays there (measured in
  nwp500-python's `tou-recovery-cap`), so that heating is finished, its
  `stop` attribute `cap`; the tank card says "at its TOU temperature".
- **The `time_to_ready` action uses the heater's own bath and shower
  sizes** when the call gives none, as the bath and shower sensors do,
  and a draw the heater reports now: it answered with the library's
  defaults, and could disagree with them.
- **The simulator's actions need no heater for a document alone.** With
  `use_heater` off, `nwp500.simulate`, `time_to_ready`, `next_recovery`,
  `forecast`, `heater_profile` and `get_scenario` take no water heater,
  so another integration can model any tank, with its own parameters,
  through the actions' responses. The simulator must be on for one
  heater.
- **What the simulator's draw flow counts.** An optional setting per
  heater beside the draw flow: delivered water (the default), measured at
  the taps after any mixing valve, or tank water, measured on the
  heater's hot outlet. nwp500-python's replay takes a tank-water gallon
  from the tank one for one, a delivered one through the mixing valve
  (`flow_volume`).
- **The simulator starts from the tank's layers, from a hot water draw
  flow.** An optional draw flow entity per heater: the household's hot
  water draw flow, the circulation's water not in it. With it,
  nwp500-python's `HomeAssistantTank` replays the heater's own entities'
  recorded history and the flow's through the tank's layers (24 hours
  the first time, then only what is new), with the circulation pump's
  runs and the air beside the heater when those are chosen, in the
  executor. The walks and the hot water sensors start from those layers
  (`HeaterState.layers_f`), the heater's probes laid over them, so the
  gallons are what is left in the tank. The actions use them for the
  heater's own scenario (its start, state and parameters); the scenario
  action's document carries them, so it walks from them sent back later,
  and a document's own layers (`state.layers_f`) are used as given, with
  a note when they aren't the heater's now, or null walks from the two
  probes. A replay that fails
  leaves the walks to the probes, with a note. Without a draw flow, the
  walks start from the profile the two probes stand for
  (`tank_profile_estimated`).
- **A measured inlet is said to be.** The walks tell the library the
  scenario's inlet is the mains as measured whenever the cold water
  supply probe gives it, so the answers drop `inlet_temp_modelled`; the
  actions say so only while the scenario's inlet is the heater's.
- **The air fit runs on its own cadence.** The air beside the heater is
  fitted to the weather by nwp500-python's `fit_location_air`, at most
  hourly and in the executor, and each simulation is given the fit: the
  library anchors every projection to the heater's newest air reading and
  repeats the fit's notes, and a failed fit's notes are kept until the
  next attempt.
- **Last status, per heater.** A diagnostic timestamp sensor on each
  heater that changes with every status the heater sends, so its history
  shows each time that heater was heard from, and its silences. The Last
  MQTT response sensor is one for the integration, moved by any heater's
  reply. With the default 30 s polling it records a row about every 30
  seconds per heater; exclude it from the recorder if you don't want that
  history.
- **Hot water simulator.** Optional, and off unless you turn it on: setup
  now offers it after sign-in, with **Skip for now**, and the options can
  turn it on or off later. It runs nwp500-python's simulator inside Home
  Assistant, from what the heater reports, and keeps three sensors up to
  date: whether the tank is heating or will heat within a day, when its
  current or next heating ends (unknown when that is past the day), and
  the electricity it is likely to use over the next day. An air temperature and a humidity sensor beside the
  heater are optional inputs. Its actions return the library's answers on
  request without touching the heater: `nwp500.simulate` (up to a week
  ahead, optionally trying setpoint and mode changes), `time_to_ready`,
  `next_recovery`, `forecast` and `heater_profile`. Each takes an optional
  scenario document laid over the heater's scenario (or alone, with
  `use_heater` off), which `nwp500.get_scenario` returns to edit; the
  library lays and validates it, and its own parameters, such as another
  tank's, pass through. Turning it on installs numpy, pandas and scipy if
  Home Assistant lacks them, with a progress step; with it off none of them
  is installed or loaded, and a test holds set-up to what it was before.
  It starts after the heater's own entities, so the water heater never
  waits for its packages. A Repairs issue reports a simulator that cannot
  start, and why: packages missing, an install that failed (retried after a
  restart), or another error (retried on a reload). Turning it off removes
  its sensors; it stores nothing of its own. It maps Home Assistant's
  entities to the library's inputs and publishes the library's answers:
  the heater's parameters are the library's defaults for its tank's size. See `docs/simulator.md`.
- **The simulator projects the air from a weather forecast.** An optional
  weather entity per heater: nwp500-python fits how the air beside the
  heater follows the outdoor air, on the last 3 days of the air sensor's
  history, or without one the heater's own air reading while its heat pump
  runs, and projects the day's air from the hourly forecast. The fit is
  made at most hourly and kept between simulations. The simulator now
  lists `weather` among its after-dependencies.
- **Hot water now.** With the simulator on, three more entities say
  how much hot water the tank can deliver now and how many whole showers
  and baths it holds, as nwp500-python's `time_to_ready` answers
  from the heater's state. Each input beyond the heater is optional and
  passed to the library as given: a cold water supply probe, a sensor on
  while hot water is in use (whether water is drawn now, and with the
  probe and the circulation pump's speed, the mains' temperature from the
  recorded long draws), and a bath's and a shower's size. Without the
  tank's layers the gallons rest on the profile its two probes stand
  for, and the reasons say so. The simulator now lists `recorder`
  among its after-dependencies, to read those histories in-process.
- **External control reports its start.** The heartbeat entity's
  `started_at` attribute is when the feature last started: Home Assistant's
  start or the entry's reload. The heartbeat alone does not show a reload.
- **Device commands in the plan (protocol 1.3).** A plan may carry
  `commands` for settings a reservation entry cannot set: Vacation for a
  number of days, power, Anti-Legionella, TOU and demand response. Each is
  sent once, as given, when its plan is adopted, and its status on the
  acknowledgement comes from what the heater then reports. Demand response
  is the exception: the heater does not report whether it takes part, so
  that command is `applied` once sent. A person's later change is not
  undone. A malformed or unknown command is rejected on its
  own, and the plan goes ahead. `protocol_versions` is now `["1.3", "0"]`.
  `docs/examples/plan-commands.json` and its acknowledgements, live and in
  shadow, are examples, and the schema now describes the ack entity's
  attributes (`ack_attributes`). (#196)
- **External control (protocol 1).** An optional, off-by-default feature
  that applies a plan from a scheduler of your own: a timeline of setpoints
  and modes, published on a Home Assistant entity. The feature writes it
  into the heater's own reservation list, so the heater keeps following it
  if Home Assistant or the scheduler becomes unavailable, and reports what
  the heater does. It reads nothing but the heater and makes no decision of
  its own. Enabling starts in Preview (`shadow`), which works out and reports
  the list it would write without writing it; Live writes it, and Stopped
  stops applying plans. Every write reads the list first, is written whole
  and counts only once the heater holds it, with a retry and then `failed`;
  each entry is read back after it fires. Entries that are not the feature's
  are kept as read. Entities show what runs, the plan, its acknowledgement,
  the program and whether the device matches it, how far the programmed plan
  reaches, the next entry, the wanted state, the last write, people's changes
  to the reservation list and a heartbeat, with a Stop button; a Repairs issue reports a feature
  that cannot start. Protocol 1 comes with compatibility promises; protocol
  0 documents are still accepted. The specification, JSON Schema and
  examples are in `docs/`, with the device tests and the staged live
  cut-over run on a real heater. With the feature off nothing of it loads,
  and a regression test holds set-up to what it was before. (#158, #191,
  #193, #194, #192, #215)

### Changed

- **Flow rates are in Home Assistant's units.** Current and recirculation
  flow are volume flow rates in gal/min or L/min. Their long-term
  statistics change unit, and the recorder offers once, in Repairs, to
  fix them.
- **The device attributes are on the water heater only**, and are not
  recorded. The other entities carried the same firmware and feature
  attributes; a template that read them there reads the water heater.
  Diagnostics hold the heater's full feature data.
- **Actions are always there.** They are registered when Home Assistant
  starts, so an automation that names one no longer fails while no heater
  is loaded. They take a target as well as a `device_id`, as the README's
  examples always did, and an unknown or unloaded heater is a validation
  error that says which. The README documents every action and event.
- **External control's entities are named, and their ids made, for what
  they say.** Plan ID (was Plan), Heater matches plan (was Plan written to
  heater, easily taken for Plan status's Written to heater), Plan
  fingerprint, External control capabilities, and Plan entry removed (was
  Manual change detected: the one report left is a person removing one
  of the plan's entries), on or off. Each entity's id is its English
  name's after the device's, fixed by its key whatever the display name:
  `sensor.<device>_plan_id`, `sensor.<device>_plan_status`,
  `binary_sensor.<device>_heater_matches_plan`,
  `binary_sensor.<device>_plan_entry_removed`,
  `button.<device>_stop_external_control`, and so on (spec section 4).
- **The simulator's heater entities are enabled.** Ambient temperature,
  DHW target temperature, HP lower off temperature setting, Energy to
  setpoint and Anti-legionella operation busy were off by default, so
  they recorded nothing for the simulator to read: without an air sensor
  the tank's replay and the air's fit went without the heater's own air,
  and the replay without its setpoint. They are now on by default, for
  every install, and with the simulator on, setup enables any of the
  heater's entities it reads that the integration disabled; one you
  disabled stays disabled, and nothing is enabled while the entry's
  "Enable newly added entities" is off.
- **The reservation switch is no longer a manual change.** External
  control's override entity (now Plan entry removed) reported the switch turned off as a
  person's change, though nothing tells who turned it off: the app, the
  heater's panel, or this integration's own reservation services. It held
  until the switch was on again, which the feature never does once it
  holds the list. The switch is the heater's to report, as its setpoint
  and mode are (Reservation schedule's `enabled`); a report an earlier
  version stored is dropped when it loads.
- **The simulator's entities are named for what they say.** No
  "Simulated" prefix: the tank's hot water now (Hot water available, Hot
  water for baths, Hot water for showers) is read from the heater as much
  as DHW charge is, and the forecasts say they look ahead (Heating
  outlook, with Heating now, Will heat, None in 24 hours and Off; Fully
  heated; Next compressor start; Electricity, next 24 hours; Bath
  ready). A timestamp's name reads with Home Assistant's relative
  time: "Fully heated · in 1 hour", "Bath ready · 10 minutes ago". Entity
  IDs already registered are kept. The on/off bath sensor (Hot water for
  baths above 0) and Hot water for (the two counts in words) are
  gone, and removed when the simulator starts.
- **Requires Home Assistant 2026.11.0 or newer.** The water heater now
  provides `native_temperature_unit`, `native_current_temperature` and
  `native_target_temperature`. Home Assistant 2026.11 deprecated the
  names without `native_` (they stop working in 2027.11) and logged a
  warning for each at startup.
- **Setting up asks only for the sign-in.** The simulator's set-up-or-skip
  page is gone: the sign-in form folds a section, *Optional features*,
  with the hot water simulator and external control, so monitoring and
  control alone is one page, as before either feature existed, and a
  household with both sets them up in one pass.
- **The options are a menu**: the update interval, the hot water
  simulator and external control each have their own page, and saving one
  no longer walks every water heater's simulator page.
- **The simulator's page asks less.** The sensors beside the heater come
  first; hot water use and the bath and shower sizes are folded
  away, their defaults named. The only weather entity, and (once the
  heater has an area) the only temperature and humidity sensors in it,
  are suggested the first time. A supply probe
  without the hot water in use sensor, which it needs, is refused. After a
  failed package install the only choice is to go on without (Home
  Assistant tries again only after a restart).
- **External control's page finds the plan entity**: the only entity
  whose attributes carry a plan is chosen; the schedule sizes are folded
  away. Its toggle now says what turning it off
  leaves: the plans' entries stay on the heater, and turned on again the
  feature counts them as yours; publish an empty plan first to clear them.
- **A renamed plan entity is followed**, and a missing one raises a
  Repairs issue until it is back.

- **Library Dependency: nwp500-python**: Upgraded to 9.14.0 (0.21.1 had
  9.4.2; what 9.13.3 and 9.4.3 change is below). The library
  reads the reservation lists the heater sends on its own topic, which the
  integration did itself before, so each list is handed over once. The
  simulator's upper element heats the tank as a rising plume, so walks
  where it runs differ from 9.13.3's.
- **Library Dependency: nwp500-python**: Upgraded to 9.13.3. What the
  integration did before is kept; the library's corrections change these:
  - **The simulator's model is replaced.** The tank is stacked layers in
    place of two zones, and the heat pump a performance map fitted on one
    NWP500-65's runs in place of the refrigerant cycle: draws, losses,
    circulation and each heat source act on the layers they reach, and
    the probes read the layers at their heights. The heat book is gone,
    and with it the reasons `no_heat_book`, `heat_book_aged` and
    `book_uncalibrated`; a walk without layers says
    `tank_profile_estimated`. The heat pump runs only with the air at 41 to
    113 °F (`heat_pump_unavailable` outside it), Electric heats again
    after its first run, and a draw runs over its time. Parameter
    documents are `heater-params/2`: an action given a `heater-params/1`
    document refuses it. The simulated times, energies and hot water move
    with the new model.
  - **The default mains is the rating test's 58 °F**, where it was one
    installation's 72.4 °F, without a cold water supply probe.
  - **Two new ways a heating stops**: `envelope`, the air leaving the
    heat pump's operating range, and `heat_pump`, the heat pump taking
    back a recovery an element was carrying. The Fully heated
    sensor's `stop` attribute and the tank card name them.
  - **A malformed scenario's parameters are the caller's mistake.** A null
    where a number goes is refused when the scenario is laid, as an invalid
    scenario, naming the field.
  - **A supply probe steady through a draw gives the mains' temperature.**
  - **Standby is walked as Power Off**, as the NaviLink app counts it:
    nothing heats. The simulator's sensors were unavailable in Standby and
    its actions refused it.
  - **Hot water from the tank's layers.** The gallons are the layers'
    water leaving the top in turn, each through the mixing valve, to the
    first the valve delivers under the line. `no_evidence_for_state`,
    `colder_than_all_evidence`, `thermocline_unlocated` and
    `estimated_from_probes` are gone from the hot water sensors' reasons.
    The 50 and 80 gal tanks' defaults are the 65's tank resized to their
    own dimensions.
  - **The heater's own air in the replay and the air fit.** Without an air
    sensor, the replay and the weather fit take the heater's own air reading
    once its heat pump has run 5 minutes. An idle reading, the cabinet's,
    has 6.2 °F taken off for the cabinet's warmth, and is flagged
    `ambient_from_idle_cabinet`: without an air sensor the heater's air
    reads cooler while the heat pump is off, and the simulated recoveries
    run longer.
  - **The tank's layers survive a restart.** Across a span the heater
    wasn't heard from or an entity was unavailable, the replay walks on,
    each value held from before (the flow for a minute, the pump's speed
    for five).
  - **The controller's corrections.** High Demand's upper element
    restarts about 4 °F short of the setpoint, Energy Saver holds its
    lower trigger while the upper tank is at the setpoint, and the
    elements answer the lower trigger no nearer than 4.1 °F under the
    setpoint.
  - **A draw window runs cold** as soon as the delivered water falls below
    the line; the allowance for a dip that no draw showed is gone.
  - **Reservations have no Vacation mode.** The library now numbers
    entry modes as the NaviLink app does: 5 is Power Off, and it refuses 6.
    Whether a mode-5 entry powers the heater off is untested. Set
    reservation's `power_off` now
    writes 5 (it wrote 6), and `vacation` is no longer offered: it wrote 5,
    which is Power Off, not Vacation; use Set vacation days. Update all
    reservations documents modes 1-5 and takes 6 only for an entry the
    heater already holds. The schedule card shows 5 as Power Off and no
    longer offers 6; an entry with another mode shows as "Unknown mode",
    and saving it asks for a mode. In the Reservation Schedule sensor's
    entries and the `nwp500_reservations_updated` event, `mode_name` reads
    "Power Off" for 5 (was "Vacation") and "Unknown (6)" for 6 (was
    "Power Off").
  - **External control: `vacation` is not a segment mode.** A `power_off`
    segment writes 5. A plan with a `vacation` segment is rejected,
    `mode_not_allowed`, since an entry cannot set Vacation; the plan's
    `vacation` command does. (#229)
  - **An old entry does not block a write.** An entry the heater already
    holds is sent back as the library's `kept`, so one with mode 6 from an
    earlier version does not make every reservation write fail.
  - **Superheat is a temperature difference.** Target and Current
    superheat use the temperature-delta device class. In Fahrenheit their
    values drop by 32 °F, so their recorded history is 32 °F too high.
  - **DR override status is an on/off flag.** It reads 0 unknown, 1 off,
    2 on, and is no longer "DR override hours remaining" in hours. If it
    was enabled and kept long-term statistics, Home Assistant reports a
    statistics issue for it to fix in Developer tools.
  - **Evaporator fan time since filter reset.** The library corrected
    `cumulated_op_time_eva_fan`: it is the fan's hours since the last
    air-filter reset, not a lifetime total, so the sensor once called
    "Cumulated evaporator fan operation time" is renamed. Evaporator fan
    run time is the lifetime total.
  - **Vacation takes 1-99 days**, as the app and the front panel do:
    Set vacation days, Set vacation duration and the away-mode blueprint.
  - **Recirculation modes follow the app.** Set recirculation mode's
    options read 1 Always on, 2 Weekly schedule, 3 Hot Button only,
    4 Off; the values sent are unchanged. The Recirculation operation mode
    sensor reads `ALWAYS_ON`, `WEEKLY`, `HOT_BUTTON_ONLY` and `OFF` (was
    `ALWAYS`, `BUTTON`, `SCHEDULE` and `TEMPERATURE`).
  - A heater reporting the operation setting 0 (Standby) is no longer
    rejected; its operation shows as unknown.
  - Expired AWS credentials are renewed with the access token before the
    password, so a changed password is noticed later than before.
  - **The simulator dates a sensor by its last report** (9.5.1), not its
    last change, so an air or humidity sensor that keeps reporting the same
    value stays in use. One that has not reported for an hour is still
    left out.
  - **`awsiotsdk` is no longer a requirement** (9.13.1). The library
    builds its MQTT connection with `awscrt` directly and requires it.
  - **A connection that dies without a disconnect is noticed in about
    a minute and a half** (9.13.1): the library's MQTT keep-alive default
    is 60 seconds, down from 1200, and the integration uses the default.
  - **A status with a code the library doesn't know is kept** (9.13.1),
    where the whole message used to be dropped and the entities stopped
    updating. A text sensor shows the code as `UNKNOWN_<code>`, and the
    operation shows as unknown.
  - **Reconnects after a token refresh sign with the new credentials**
    (9.13.1), and a failed resubscribe after a reconnect no longer loses
    subscriptions.
  - **Each command carries its own `sessionID`** (9.13.1), which the
    heater's reply repeats. To see what the heater was sent, set the
    `nwp500.mqtt.payloads` logger to `debug`: one line per MQTT message,
    MAC addresses redacted.
  - **A resumed MQTT session drops replayed replies** (9.13.2). The
    integration connects with a clean session, so this changes nothing
    here.
  - **The heat source's and DR event's zero codes are named for what
    they are** (9.13.3): no heat source running (`HeatSource.NONE`) and
    no DR event (`DREvent.NOT_APPLIED`), where both were `UNKNOWN`. The
    simulator's history reader takes Current heat source's new states
    below as well as the old ones, so its history reads the same across
    the change.
- **Five sensors show their states in words.** Current heat source, DR
  event status, Recirculation operation mode, Temperature type and
  Temperature formula type were text sensors showing the library's enum
  names (`HEATPUMP`, `UNKNOWN`). They are now enum sensors with translated
  states: Current heat source reads None, Heat pump, Electric, or Heat
  pump and electric. It showed `UNKNOWN` whenever the heater wasn't
  heating. The recorded states are lowercase keys (`none`, `heat_pump`,
  `electric`, `heat_pump_and_electric`; `not_applied`, `run_normal`,
  `shed`, `load_up`, `advance_load_up`, `customer_peak_event`,
  `grid_emergency`; `always_on`, `weekly`, `hot_button_only`,
  `no_recirculation`; `celsius`, `fahrenheit`; `asymmetric`, `standard`),
  so an automation that compares these sensors' states to the old names
  needs the new keys. A code with no state, such as the recirculation
  mode's protocol "unknown" or a code the library doesn't know, reads
  unknown.
- **Library Dependency: nwp500-python**: Upgraded to 9.4.3. The library
  now checks every reservation entry before a list write, against the
  setpoint range the heater reports, instead of sending it for the heater
  to clamp. An Update all reservations call with an out-of-range entry now
  fails ("Failed to update reservations", the reason in the log).
  External control rejects a plan with a setpoint outside the heater's
  range as `setpoint_out_of_range` before it writes anything.
  (eman/nwp500-python#148)
- **Names in sentence case.** Entity, attribute and service names follow
  Home Assistant's style ("Tank upper temperature", "Set reservation");
  acronyms such as DHW, MQTT and TOU are kept. Only the displayed names
  change: entity ids stay as they are. "Navilink" is spelled "NaviLink".
  Service help no longer mentions the integration's internals. (#197)
- **External control diagnostics.** While external control runs, the
  integration's diagnostics include its options, what each heater runs, the
  plan, its acknowledgement, the last write, people's changes and the
  program. With it off the output is unchanged. (#197)

### Fixed
- **Reauthentication and reconfiguring reload the entry once**, in the way
  Home Assistant 2026.12 requires.
- **A failed first MQTT connect is retried**, at most once a minute; bad
  credentials start reauthentication instead of being retried forever;
  and a shut-down entry stays shut down.
- **`set_reservation` writes from a fresh read** of the heater's list.
- **A change to Home Assistant's unit system is followed at once**: the
  heater is refreshed in the new unit rather than at the next update.
- **Diagnostics redact the MAC address in the MQTT timeout history**,
  which carried it unredacted.
- **Availability follows the time since the heater's last status.**
- **The water heater** restores the mode from before Vacation only after a
  Vacation, honours `operation_mode` in `set_temperature`, and reports
  values in the unit the library uses.
- **The setpoint number** takes the water heater's limits and step, and
  **turning anti-legionella on** keeps the heater's period.
- **Device information that arrives later** is written to the device
  registry.
- **The simulator**: switching it off stops it once and forgets it, its
  record is read as it was between writes, and the options of heaters not
  loaded now are kept.
- **External control**: a segment a newer plan moves inside the lead is
  put in force; a landed write of an older plan does not count for the
  new one; a refused segment stays refused across a restart; a retry that
  finds its write landed clears the failures; a plan republished while
  Home Assistant was down is adopted; an unusable stored plan is
  withdrawn; a write is recorded before it is sent; a command judged on
  an old status says so; and a removed segment is never named as in
  force.
- **Unloading cancels a forced MQTT reconnect**, and cancelling a waiting
  call is no longer swallowed.
- **The plan fingerprint is unknown until the heater's list is read.**
  After a restart or a reload, External control's plan fingerprint could
  show its program before the heater's reservation list had been read, as
  when the heater did not answer the read at setup. Its `entries` then
  left out every entry that is not the feature's, such as one added in
  the app, until the next read up to 20 minutes later. It is now
  `unknown`, with `entry_count` and `entries` null, until that read, as
  `entries_available` already was (issue #295).
- **A reconnect no longer brings back old messages.** The MQTT
  connection kept a persistent session, so after time away the broker
  replayed what it had queued, and an old reply could be taken for the
  heater's current state: on a test heater a 20-minute-old reservation list
  made External control report a plan entry as removed by a person. Each
  connection is now a clean session. nwp500-python restores the
  subscriptions on every reconnect.
- **The MQTT client ID stays the same across restarts.** A start that
  restored the stored tokens skipped sign-in, had no user info, and
  connected with a random client ID instead of the installation's own.
  The account's `user_seq` is now stored with the tokens and used when
  sign-in is skipped. An existing installation stores it at its next
  sign-in.
- **Reservation lists the heater sends on its own topic are read.** The
  heater is asked to answer a list read or write on the reading client's
  topic, and sometimes answers on its own topic instead. The library
  listened for the list on the client topic only, so those answers were
  dropped, the read timed out, and external control failed the write it
  read for, retried a minute later and, on a second miss, paused writing
  for 15 minutes. In a test session it happened to one read in a dozen.
  The list is now taken on the heater's topic too (by the library from
  9.14.0), and a write echoed there is confirmed.
- **A reservation read that gets no reply asks again.** The reservation
  service and external control's reads before and after a write wait for
  the heater's list. When no reply comes, on any topic, they now ask up to
  three times before giving up, as the setup and periodic reads already
  did.
- **External control: changing the plan entity drops the old entity's
  plan.** The plan in force was kept across the change and compared with
  the new entity's document by `issued_at`, so an older plan there was
  rejected as superseded and the old entity's plan stayed in force, and
  was written once the mode went live. Start-up now drops a stored plan
  that came from another entity.
- **External control: a stop is `pending` until its entries are gone.** A
  plan that withdraws entries, an empty one included, read `programmed`
  while writing was paused and the earlier plan's entries were still on
  the heater, where they would fire. It now reads `pending` while the
  heater holds entries, not yet fired, that the plan wants removed. A
  person, or another client, removing one of those entries is no longer
  reported as a deletion of the plan's.
- **External control: a failed step stays `failed`.** A step whose write
  failed showed `scheduled` once it came within the near-term lead while
  writing was paused, and `ended` once a later step started, as if it had
  run. It now stays `failed`, as does one whose read-back found the heater
  did not apply it, and a confirmed write later clears a write failure
  only for steps that have not ended.
- **External control: a power-off step is not failed by read-back.** A
  heater a `power_off` entry turns off keeps its own setpoint, so
  read-back, which compared the entry's setpoint too, marked the step
  `not_applied_on_device` and the plan `partly_programmed` until the next
  step. A `power_off` entry is now checked by its mode alone. Found on the
  heater, where the entry did power it off (spec section 8.3).
- **External control: an entry moved past an occupied minute fires.** A
  plan entry that shares its minute with another enabled entry moves a
  minute later, so it fires after its step begins. At the step's start
  the feature removed it from the heater's list, before it could fire,
  and reported the step `in_force`: the heater never took the step's
  state. The entry now stays until it fires, and the step is `programmed`
  until then.
- **External control: timings across the autumn clock change.** The
  read-back's wait, the minute's grace after an entry fires and the
  horizon were added on the wall clock, so for an entry in the repeated
  hour (01:00 PST) they came an hour early: its read-back counted as
  stale at once and was skipped. They are counted in elapsed time.
- **The schedule card saves again.** It sent the entries it was given back
  with their display fields (`days`, `time`, `mode_name` and others), which
  Update all reservations refuses, so every edit, deletion, copy and switch
  failed while the heater held any entry, with nothing shown but a browser
  console error. It now sends each entry's six device fields.
- **Duration sensors use Home Assistant's time units.** The library reports
  `days` and `hours`, which a duration sensor rejects: the Anti-Legionella
  period, the vacation days and the demand response override logged a
  warning at start-up. They now report `d` and `h`. (#216)
- **Services stay while another entry is loaded.** Unloading one Navien
  entry, or a reload that failed, removed the integration's services for
  every entry. They are now removed with the last entry. (#219)
- **The Set reservation temperature works in Celsius.** The service reads
  the temperature in Home Assistant's own unit, but its field was a slider
  fixed at 80-150 °F, so a Celsius value could not be entered. It is now a
  plain number box; the heater's range is still checked. (#197)
- **External control's entities reach `mqtt_statestream` after a start.**
  Statestream publishes changes and listens only from Home Assistant's
  start, so a broker without retained copies got none of the entities that
  had not changed since, such as the capabilities, until the entry was
  reloaded. They now write their states again, unchanged, once Home
  Assistant has started and on every MQTT connection. (#202)
- **Reservation services report a write the heater did not take.**
  Set reservation, Update all reservations and Clear all reservations
  reported success once the list was sent, so a write the heater lost was
  reported as done. They now use the confirmed write the external control
  feature uses. A call returns once the heater's echo, or a read after it,
  shows the new list, and fails otherwise, saying what the heater holds. No
  call retries; that is the caller's to decide. Update all reservations and
  Clear all reservations now also hold the reservation lock, as Set
  reservation did, so they cannot interleave with another list write. (#212)
- **A command's opaque `detail` is no longer echoed on its acknowledgement.**
  `detail` is set by the feature only when a command is rejected or
  refused, so an echoed one could pass for the feature's. A command's own
  acknowledgement keys now always win, as a segment's do. The spec also
  says that a command id shared with another command or a segment rejects
  the whole plan (`duplicate_id`), as it always has.

## [0.21.1] - 2026-09-25

### Fixed
- **Turning the water heater off powers it off.** It sent the operation
  mode command with mode 6, the value the heater reports while powered
  off. The unit tested took that as Energy Saver and kept running, and a
  recovery started two minutes later. Turning off now sends the heater's
  power command, as the Power switch always has; the heater then reports
  itself off. This covers the card's off control, `water_heater.turn_off`,
  and restoring "off" when away mode ends. (#160)
- **Turning the water heater on no longer changes its mode.** It set
  Energy Saver whatever the heater was doing. It now sends the power
  command, and only when the heater reports it is off or has not reported
  yet; a heater that is already on is left as it is. (#160)
- **The water heater's setpoint range is the device's own.** Its minimum
  and maximum now come from the range the device reports in its feature
  data, instead of the wider 80-150 °F platform constants. A setpoint
  between 80 °F and the device's minimum (104.9 °F on a typical unit) was
  accepted, rejected by the library, and reported as a success. It is now
  refused up front with the device's range in the message. A value the UI
  shows only because it rounds the limit, such as 150 °F for a maximum of
  149.9 °F, is accepted and sent as the device's limit. The constants still
  apply until the feature data arrives. (#157)
- **Failed commands fail the service call.** When the water heater, the
  Target Temperature number or any switch could not send a command, the
  failure was only logged and the call reported success, so automations and
  scripts could not tell nothing had changed. The call now raises an error.
  This covers a failed publish, a value the library rejects, and a command
  the device refuses. A refused command is now logged as a warning with the
  library's reason, so it is visible at the default log level; periodic
  queries that are refused stay at info. (#157)
- **Away mode keeps the mode to restore when a command fails.** A failed
  "away mode on" no longer overwrites the saved mode, and a failed "away
  mode off" keeps it so the next attempt restores the same mode. (#157)

## [0.21.0] - 2026-09-17

### Added
- **Lifetime counters from the installer diagnostics query.** nwp500-python
  9.4.0 added the `st/td/rd` query the NaviLink app's installer screen uses,
  which the device answers from any account. The integration asks for it at
  setup and on the schedule refresh cycle and exposes the reading as sensors:
  Lifetime Heat Pump Energy and Lifetime Heating Element Energy (Wh,
  `total_increasing`, enabled by default, usable as Energy dashboard
  sources -- the library verified they match the energy query's lifetime
  totals); Days Since Installation; run time (hours) and start count for the
  compressor, evaporator fan, upper and lower heating elements and
  recirculation pump; and event counts for freeze protection, dry fire,
  condensate overflow, water leak, heat pump errors and abnormal discharge
  and suction temperatures (all disabled by default, diagnostic). Counters
  whose units the vendor does not document -- demand-response operation
  times, hot-water draw statistics -- are in the integration's diagnostics
  download rather than shown as sensors with a made-up unit.
- **`get_energy_usage` can report whole years, one total per month.** Pass
  `years` (2000-2099) instead of `year`/`months` to send the monthly query
  the NaviLink app's usage screen sends; the report then carries
  `lifetime_total` and one entry per year with date-stamped months. The two
  forms cannot be combined in one call.
- **`set_air_filter_life` service** sets the air filter service interval:
  0 (alarm off) or 1000-10000 evaporator-fan hours in steps of 500, the same
  picker the app offers. Validated before any device is involved. The device
  reports the interval back as the Air Filter Alarm Period sensor.
- **`reset_condenser_fault` service** clears a condenser fault. Installer-only
  in the app; the gate is in the app, and a consumer account's device
  acknowledges it.
- **`set_vacation_duration` service** changes the vacation day count (1-30)
  without changing the operation mode, which `set_vacation_days` does.
- **Recirculation Schedule sensor** (diagnostic) reads the recirculation
  pump schedule with the new query, the same way the Reservation Schedule
  sensor reads reservations: entry count as state, entries and a schedule
  hash as attributes. A `nwp500_recirculation_schedule_updated` event
  fires on each read. Only created, and only requested, on a device whose
  features report recirculation scheduling; the library refuses the query
  on any other. The library verified the read on a unit without a pump
  (empty, disabled schedule); the write remains unexposed until its echo
  has been seen on a unit with one.
- The diagnostics download includes the full installer diagnostics reading
  and the recirculation schedule per device, once the device has answered.

### Changed
- **Library Dependency: nwp500-python**: Upgraded to 9.4.2
  9.4.1 resets the reconnect attempt counter after a successful reconnect,
  so every AWS IoT disconnect reconnects with the same short backoff as the
  first one instead of each day's outage starting where the last one
  stopped -- over a four-day run the first delay had grown from about 1s to
  12s. 9.4.2 makes the typed response handlers say, at DEBUG, when they
  decline a message -- wrong topic suffix, no data under the expected key,
  or a reply naming another device. Those three dropped a message in
  silence, which left a dropped reply and a reply the cloud never sent
  looking identical in the logs.
- **The library's new session-end-on-disconnect is switched off.** 9.4.0's
  `disconnect()` publishes the app's `st/end` query to every subscribed
  device, as the NaviLink app does when it leaves a device screen. This
  integration disconnects only to reconnect or to shut down, and what the
  query does to other clients of the same device -- the phone app, a second
  Home Assistant instance -- is not known, so
  `MqttConnectionConfig(send_session_end_on_disconnect=False)` keeps the
  behaviour every earlier version had.
- A command the library refuses on the device's feature flags is logged
  once at INFO, naming the feature, instead of as an error; the service
  call still fails. Read-only queries (reservations, energy, diagnostics,
  recirculation schedule) no longer trigger a device status request
  afterwards, which removes one status round trip per read from every
  schedule refresh cycle: three on a device with recirculation scheduling,
  two on any other.
- The `set_air_filter_life` hours field is a dropdown of exactly what the
  device accepts -- Off, then 1000-10000 in steps of 500 -- instead of a
  number box that could offer 500 and not reach 0.
- The Recirculation Schedule sensor is also created after setup, on the
  first feature update that reports scheduling support, for a device whose
  initial device-info reply was lost.
- The energy report's `total` is documented as the device's lifetime total.
  9.4.0 checked live that the device reports the same `total` whatever
  period is asked for; the key is unchanged, and per-month totals are still
  summed from the days shown.
- 9.4.0 fixes in the library that this integration benefits from without
  code changes: energy, reservation, TOU, diagnostics and recirculation
  replies are no longer delivered to another device's callback on accounts
  with two water heaters (the library now checks the reply's MAC), and
  unsubscribing one of several wildcard subscriptions no longer removes the
  wrong handler.
- 9.4.0 removed six MQTT commands the NaviLink app never sends
  (`check_firmware_update`, `reconnect_wifi`, `reset_wifi`,
  `set_freeze_protection_temperature`, `run_smart_diagnostic`,
  `update_weekly_reservation`) and reshaped the recirculation schedule
  models. The integration used none of them, so nothing changes here.
- **Routine MQTT reconnects and recovered schedule reads no longer log
  warnings.** AWS IoT drops the connection about once a day and the library
  reconnects within seconds, but the first update cycle in that gap logged
  an ERROR. A disconnect now warns once, on the first update cycle that
  finds it still down two minutes on. The threshold is elapsed time rather
  than a count of cycles, because the scan interval is configurable from
  10s to 300s; it is a floor checked on the cycle, so a long interval
  defers the warning to its next poll and an outage that starts and ends
  between two cycles is never warned about -- which is the point.
  Likewise, each missed reservation-schedule reply logged a WARNING even
  though the automatic retry recovered every one over a four-day run; the
  per-attempt timeout is now DEBUG, and a warning is logged only when
  every attempt goes unanswered.

### Fixed
- **The lifetime energy sensors no longer sit unknown for twenty minutes
  after a restart.** The cloud does not always answer the installer
  diagnostics query: on one restart no reply reached the response topic at
  all, while the next cycle's identical request was answered in 4s. The
  request was only repeated on the schedule refresh cycle, so nothing asked
  again until then, leaving Lifetime Heat Pump Energy and Lifetime Heating
  Element Energy blank on the Energy dashboard meanwhile. The read now
  waits for the reply and asks once more if none arrives, on the same terms
  as the reservation read. A device that never answers is still left to the
  next refresh, now with a warning rather than silence.
- **The recirculation schedule read got the same treatment**, for the same
  reason: it was published and not waited on, and its sensor sat unknown
  until a later cycle whenever a reply went missing.

## [0.20.1] - 2026-09-01

### Fixed
- **Setup no longer fails when the cloud reports a null error code.**
  Some devices come back from `/device/list` with `"error": {"errorCode":
  null}`. nwp500-python 9.3.1 typed `DeviceErrorSummary.error_code` as
  `ErrorCode | int`, so the null failed validation of the whole `Device`,
  the listing was unparseable, and the integration could not set up at all
  -- "Failed setup, will retry", with no working entities until a rollback
  to 0.19.x. 9.3.2 types the field `ErrorCode | int | None`, so a null now
  parses as "the cloud recorded no code", which is not the same claim as
  `NO_ERROR`. The Cloud Error Code sensor already reported nothing for a
  missing code and is unchanged; diagnostics now emit `error_code: null`
  rather than the string `"None"`, which read as a fault named None.
  Reported in [#131](https://github.com/eman/ha_nwp500/issues/131).

### Changed
- **Library Dependency: nwp500-python**: Upgraded to 9.3.2

## [0.20.0] - 2026-08-30

### Fixed
- **The reservation schedule is read at setup instead of merely requested.**
  Setup published `request_reservations` and moved on, so a reply that never
  arrived was indistinguishable from one that did -- and nothing retried
  until the periodic refresh, roughly twenty minutes later, leaving the
  Reservation Schedule sensor `unknown` for that whole window. Observed in
  the wild rather than theorised: the request went out 2.2s into setup, the
  device answered on its MQTT topic, and the subscription callback never
  ran. Setup now waits for the reply and asks again once if it does not
  come, and the periodic refresh waits and retries on the same terms so a
  dropped reply there costs another request rather than a full cycle of
  stale state. Because waiting has a cost, the setup reads run for every
  device at once rather than device by device -- otherwise silent devices
  would multiply the wait by the size of the account -- and the periodic
  refresh runs as a task per device instead of inside the status polling
  loop, where every device reaching the refresh cycle on the same update
  could have stalled status polling past its own interval. Best-effort
  throughout: a device that never answers is still left to the next
  refresh and never fails setup.
- **Reconfigure now saves the new password.** The reconfigure step called
  `_abort_if_unique_id_configured()`, but in a reconfigure flow the entry
  matching that unique ID *is* the entry being reconfigured -- so the flow
  aborted with "already_configured" before the credentials were written,
  and the one thing it exists to do, updating a changed Navien password,
  silently did nothing. It also merged a stray `title` key into the entry's
  data. Replaced with `_abort_if_unique_id_mismatch()`, which is the helper
  meant for reauth and reconfigure, and covered by tests that drive the real
  flow machinery rather than mocking the abort helper away.
- **Reauth no longer accepts a different account.** `reauth_confirm` never
  checked the submitted email against the entry's unique ID, so signing in
  with another Navien account rebound the entry to it while every device,
  entity and MQTT subscription stayed keyed to MACs from the original
  account. It now aborts with `wrong_account`.
- **Wrong passwords are reported as wrong passwords.** `validate_input`
  decided a failure was an auth failure by looking for "401" or
  "unauthorized" in the exception's text. It now catches the library's
  typed exceptions: `InvalidCredentialsError` is the only one carrying the
  invalid-login contract and maps to `invalid_auth`, while a bare
  `AuthenticationError` -- which the library also raises for non-401
  service errors and unparseable responses -- maps to `cannot_connect`, so
  a Navien outage no longer tells the user to change a working password.
- **Rejected credentials now lead to a reauth prompt.** `force_reconnect`
  retried indefinitely. When the cause was a revoked or changed password
  every attempt failed identically, so it spun at the 60s backoff cap
  forever -- logging warnings, never escalating, never telling the user what
  to fix. It now gives up after three consecutive credential rejections and
  reports through the same path the library's own reconnect loop uses,
  which starts the reauth flow. Only a rejected login escalates, and only
  `InvalidCredentialsError` means that: nwp500-python raises it for a 401
  or an "invalid"/"unauthorized" message, and turns every other non-200
  from that same response -- along with unparseable responses and internal
  state errors -- into a bare `AuthenticationError` that also defaults to
  `retriable=False`. Outages, brokers refusing connections, AWS SDK errors
  and missing-token conditions all keep retrying on the existing backoff
  instead of prompting the user to replace credentials that are valid.
- **Out-of-range water heater setpoints are reported.** `async_set_temperature`
  logged and returned, leaving the user looking at a temperature they
  believed they had changed. It now raises `ServiceValidationError`. Its
  docstring also described a library call the code does not make.
- **Empty energy usage reports work again after a timeout.** Once any
  `get_energy_usage` request timed out, the flag guarding against a late
  reply latched on for the life of the coordinator, so every genuinely empty
  period reported as a timeout ever after. The guard is now a bounded
  window rather than a latch. It is deliberately *not* cleared by the next
  matching reply: that reply is not necessarily the outstanding one, so
  doing that let a late empty reply -- which, carrying no months, matches
  every request -- be accepted as some third request's answer, presenting
  an all-zero report as measured data.
- **Diagnostics no longer mangle non-MAC identifiers.** The bare 12-hex
  branch of the MAC pattern had no boundaries, so it matched any 12
  characters of a longer hex or numeric run -- chewing digits out of epoch
  timestamps and splitting long identifiers into "**REDACTED**" fragments.
  The pattern is now fenced by hex-character boundaries.
- **The TOU schedule is read at setup.** Setup requested the initial
  reservation schedule but never the TOU plan, which is only re-read every
  40 update cycles -- so the TOU Schedule sensor read `unknown` for roughly
  the first twenty minutes after every restart while its reservation
  counterpart was populated immediately. The plan is now read once during
  setup. It is a REST read keyed by the controller serial number that only
  the MQTT device-info response publishes, so a device that has not
  reported yet is skipped quietly and left to the periodic refresh rather
  than logged as a failure.
- **Diagnostics keep their connection detail.** The location PII keys were
  redacted through the global key set, which matches at any depth, so a
  generic name like `state` blanked unrelated fields. Location redaction is
  now scoped to the location block itself.

- **`release.sh` inserted the version heading into prose.** Its CHANGELOG
  substitution matched `## [Unreleased]` anywhere on any line, not just the
  heading, so cutting a release rewrote the places this file *quotes* that
  string while describing the release tooling -- dropping a version heading
  into the middle of a sentence, and into a code span running across two
  lines. Both substitutions are now anchored to a whole line, and the
  heading one applies only to the first match. Covered by tests that run
  the real script against a throwaway repository.
- **`update_nwp500_version.py` wrote its CHANGELOG entry above the title.**
  With an empty `## [Unreleased]` section it fell back to
  `content.replace(section, ...)` with `section` empty, which inserts at
  offset 0 -- so the upgrade bullet landed before `# Changelog`. The
  section is now rewritten by span.

### Changed
- **Every temperature-bearing call is serialized against a unit system
  change.** Only `set_reservation` checked; `update_reservations` and the
  water heater's `set_temperature` did not, despite carrying temperatures
  that could be read in the wrong scale mid-transition -- nor did the
  target-temperature Number entity, which issues the same `set_temperature`
  command. All four now hold
  the coordinator's new `unit_transition_guard` across validation *and*
  dispatch, rather than reaching into a private attribute with `getattr`
  and then yielding. Checking a flag first was not sufficient for the
  water heater: the conversion to device units happens inside the library,
  after the publish has awaited, so a transition starting in between would
  encode a setpoint validated in one scale using the other. The guard holds
  `_unit_system_lock`, which `_atomic_unit_system_change` also requires, so
  a transition cannot interleave.
- **The bundled Lovelace cards escape interpolated values.** Entity names,
  states, units and card configuration were written straight into
  `innerHTML`. All such values now go through an `esc()` helper. The
  schedule card's `pad()` additionally validates: it formats the
  device-supplied reservation `hour` and `min`, whose result lands inside a
  quoted `title` attribute, so a malformed entry could otherwise have
  broken out of the attribute. It now coerces through `Number` and renders
  `--` for anything non-finite, which cannot carry markup at any call
  site.

- **Library Dependency: nwp500-python**: Upgraded to 9.3.1
- **The `request_tou_settings` service now reads the plan over REST.**
  nwp500-python 9.3.1 removed `NavienMqttClient.request_tou_settings()`:
  the device has no MQTT read for its TOU schedule -- `ctrl/tou/rd` is the
  *write*, and the device answers on `res/tou/rd` only to confirm one -- so
  the request this integration published never produced a schedule and, on
  9.3.1, would have raised `AttributeError`. The service now reads the
  stored plan from the cloud with `get_tou_info()` and publishes it exactly
  as a device reply was published: into the coordinator's `tou_schedules`
  and onto the bus as `nwp500_tou_updated`. The TOU Schedule sensor and
  anything listening for that event are unaffected -- the REST plan is
  flattened into the same shape the MQTT write confirmation arrives in --
  and the periodic schedule refresh now actually populates it. The read
  itself is pure REST, but it is keyed by the controller serial number,
  which only the MQTT device-info response publishes: it therefore still
  needs the device to have been heard from at least once since Home
  Assistant started. Writes (`configure_tou_schedule`) and the TOU switch
  are unchanged.

### Added
- **The device's last recorded fault is now readable while it is offline.**
  `/device/list` returns an `error` block that nwp500-python 9.3.1 models
  for the first time. The cloud keeps it independently of the live MQTT
  status, so the new **Last Reported Error** diagnostic sensor still
  reports the fault -- and, in its `occurred_at` attribute, when it
  happened -- at times when the existing Error Code sensor, which follows
  the MQTT status, has gone unavailable. Its availability deliberately
  follows the coordinator rather than MQTT staleness, so it survives the
  device going offline. A code the library's enum does not know is reported
  as its number rather than breaking the sensor.
- **Descaling window sensors** (**Descaling Start** / **Descaling End**),
  from the `descaling` block the same response carries. Both ends are unset
  on a device with no descaling scheduled or recorded, which is the common
  case, so these are disabled by default.
- **`model_type_code` and `installer_id`.** `deviceInfo` gained both in the
  cloud API and 9.3.1 models them. `model_type_code` is exposed as an entity
  attribute; both appear in a diagnostics dump, with `installer_id` redacted
  as it identifies another party and omitted entirely when the cloud did not
  populate it. Entity attributes now read the device object the coordinator
  currently holds rather than the one captured at platform setup, so this
  and `connected` follow the periodic refresh instead of staying frozen.
- **The device card now shows a model identifier.** Home Assistant renders
  `model_id` beside the model name, and it was never set. It is filled from
  the `model_type_code` the device reports over MQTT -- `NPF` on a heat pump
  water heater -- with an unrecognised code shown as its number. (The
  identically named REST field 9.3.1 adds is not used for this: the cloud
  returns it as null, and the device's own report is both populated and
  already available.)
- The device list is re-read every 20 coordinator cycles (~10 minutes at the
  default scan interval) so this cloud-side metadata stays current. It was
  previously fetched once, at setup. The re-read refreshes the devices
  already known, by MAC, rather than adopting the listing: entities and MQTT
  subscriptions are created once at setup and keyed to the devices known
  then, so a device the cloud momentarily omitted must not vanish, and a
  newly registered one cannot be adopted without a reload. A failed, empty
  or malformed re-read changes nothing.

- **On-demand energy usage report: the `nwp500.get_energy_usage` service.**
  The device keeps daily energy totals split between the heat pump and the
  resistive elements -- the split that matters, since element usage costs
  roughly three times as much per unit of heat -- and reports them only
  when asked. The service asks, waits for the reply, and returns it to the
  caller as a report; nothing is recorded and no entity is created, so it
  costs nothing when not in use. Defaults to the current month, accepts a
  year and several months at once, and date-stamps each day (the protocol
  numbers days only by their position in the month's list). The device
  answers on a topic keyed by MQTT client rather than by device -- the
  reply identifies neither the device nor the request -- so reports are
  served one at a time and a reply is accepted only while a request for
  that period is outstanding. A reply that arrives after its own request
  gave up is discarded rather than handed to whoever asked next.

## [0.19.0] - 2026-08-22

### Fixed
- **Three CI jobs were passing without running anything.** The `[testenv]`
  section in `tox.ini` had no `commands`, so `tox -e py314`, `tox -e mypy` and
  `tox -e basedpyright` installed their dependencies and exited successfully
  having executed no test or type check. Tests only ever ran via the separate
  coverage job; the type checkers had never run at all. All three now have
  explicit commands.
- **Per-module mypy settings had never been applied.** They were written as
  `["tool.mypy-homeassistant.*"]`, which TOML parses as a quoted *top-level*
  key rather than a mypy section, so mypy silently ignored all nine of them.
  Rewritten as a single `[[tool.mypy.overrides]]` block. Enabling it (together
  with the fix above) surfaced 10 real type errors, now resolved.
- **A failed setup left a live MQTT session behind.** The coordinator's first
  refresh runs `_setup_clients()`, which may already have opened an auth
  session, connected MQTT and started periodic request tasks before failing.
  Home Assistant discards that coordinator and retries with a fresh one, so
  each retry stranded a connection. `async_setup_entry` now shuts the
  coordinator down before re-raising.
- **`.github/copilot-instructions.md` declared `Current Version: 9.0.0` while
  the manifest pinned 9.3.0** — three minor releases stale, and invisible to
  the new pin checker because the number was not package-qualified. The
  duplicate is removed in favour of pointing at the manifest, and the checker
  now documents the forms it can actually verify.
- `.github/CI.md` still described the deprecated-API job as running Python 3.13
  and did not mention the dependency-pin job at all.
- **Frontend asset checks no longer block the event loop.** `async_setup`
  stat-ed three bundled card files inline; they are now checked in a single
  executor job. Each asset is also registered independently, so a missing
  schedule card no longer suppresses the visual card and its image.
- **README.md advertised nwp500-python v9.2.1 while the pin was 9.3.0.** The
  update script listed `README.md` among the files it rewrites, but its
  patterns only matched `nwp500-python==X.Y.Z`, never the README's
  `[nwp500-python v9.2.1](...)` link form — so it reported "No changes" and
  the reference drifted a full release behind.
- **A mistyped version made the update script lie.** It took the old version
  as an argument, so a typo matched nothing, rewrote no files, exited 0, and
  still added a CHANGELOG entry announcing the upgrade. The current version
  is now read from `manifest.json` and cannot be passed in.
- **Both Dependabot ecosystems had been failing every week.** The `pip` entry
  pointed at `/custom_components/nwp500` expecting to read `manifest.json`,
  which Dependabot's pip ecosystem cannot parse (`dependency_file_not_found`);
  it now points at the root `requirements.txt`. The `docker` entry pointed at
  `/`, which holds no Dockerfile (`No Dockerfiles nor Kubernetes YAML found`);
  it now points at `/.devcontainer`.

### Changed
- **The coverage gate now measures the whole integration.** `coordinator.py`
  (the largest module) and `diagnostics.py` were excluded from coverage while
  the gate claimed 80%, and `except Exception` was excluded line-wise.
  `diagnostics.py` turned out to be at 100% — omitting it was pure loss.
- **Coordinators now live on `entry.runtime_data`** instead of
  `hass.data[DOMAIN][entry.entry_id]`, with a typed `NWP500ConfigEntry` alias.
  This drops the multi-entry bookkeeping the integration no longer needs given
  `single_config_entry: true`, including the `isinstance` scan in the service
  handler and the reference-counting guard around service teardown.
- **Service registration and teardown are driven by one `_SERVICES` table**,
  rather than twelve `async_register` calls mirrored by twelve
  `async_remove` calls that could drift apart.
- Coverage flags moved out of pytest's `addopts` and into tox's coverage env,
  so running a single test file no longer fails the coverage gate.
- **`requirements.txt` now holds only runtime pins, halving the pin sites.** It
  mirrors `manifest.json`; development tooling moved to PEP 735
  `[dependency-groups]` in `pyproject.toml`, the current standard location.
  `tox.ini` installs from those files instead of repeating the versions in
  four environments, so it carries no pins at all. Counting both packages,
  hand-maintained pin sites drop from 16 to 8 — the manifest, its
  `requirements.txt` mirror, and the two user-facing "install this" error
  strings.

  `[testenv:coverage-html]` was also re-declaring `commands_pre` identically
  to `[testenv]`, which it already inherits; removing the copy took two more
  pin sites with it.

  The groups mirror the tox environments rather than lumping everything into
  one, so each still installs exactly what it did: the test env resolves Home
  Assistant through `pytest-homeassistant-custom-component`, the type checkers
  resolve it directly. Verified across recreated environments — Home Assistant
  2026.8.3, nwp500-python 9.3.0, awscrt 0.36.1 and aiohttp 3.14.3 in every
  one, unchanged.

  `tox-uv` is now declared in the `dev` group instead of being installed ad
  hoc by the devcontainer, since `runner = uv-venv` in `tox.ini` requires it.
  A full local setup is `uv pip install -r requirements.txt --group dev`.

  The base test environment previously installed `awsiotsdk` with
  dependencies and `nwp500-python` with `--no-deps`. It now installs
  `-r requirements.txt` in one step, which matches how Home Assistant installs
  manifest requirements at runtime. Verified on a recreated environment: the
  resolved versions of `aiohttp`, `pydantic`, `awscrt` and `awsiotsdk` are
  unchanged, and all tests pass.
- `scripts/update_nwp500_version.py` now discovers files by scanning instead
  of from a hardcoded list, handles the README link form, and can bump
  `awsiotsdk`. Its CHANGELOG update was also searching the whole file, so it
  matched a bullet from a past release and silently changed nothing while
  reporting success; it is now scoped to `## [Unreleased]

## [0.19.0] - 2026-08-22`.
- Both CI jobs that execute `scripts/` ran on Python 3.13 while ruff formats
  that directory for 3.14. The existing script happened to still parse; a
  reformat would have broken it. Both jobs now run 3.14.
- **Removing the energy sensors dropped in nwp500-python 9.3.0 is now a config
  entry migration** (`async_migrate_entry`, minor version 1 -> 2) instead of a
  full entity-registry sweep on every single setup. Existing entries are swept
  once on upgrade and then stamped; new installations never run it. Entries
  written by a future major version are refused rather than modified.
- **Releases now fail if the git tag and `manifest.json` disagree.** HACS
  installs the manifest version, so a hand-cut tag could previously ship a
  build whose reported version did not match the release.
- HACS validation no longer runs twice on every branch push (`on: push` had no
  branch filter alongside `pull_request`).

### Added
- **Tests for the version tooling itself** (`tests/unit/test_version_tooling.py`),
  covering every recognised reference form, the historical-prose exclusion, the
  no-op and refusal paths, an `awsiotsdk`-only bump, and both CHANGELOG shapes.
  Spot-checked by mutation: dropping the "refusing to record an upgrade"
  guard, restoring the whole-file CHANGELOG search, and letting the rewriter
  touch bare prose each fail at least one test.
- **`scripts/check_dependency_pins.py`, run in CI, makes a missed version bump
  impossible.** `manifest.json` is now the declared single source of truth for
  pinned versions — it is what Home Assistant installs and what hassfest
  validates. The checker scans every tracked file and fails if any pin
  disagrees with it.

  It scans every file git does not ignore, tracked or not — listing only
  tracked files made the check pass locally and fail in CI for a file that had
  been created but not yet `git add`ed, which is the worst behaviour a guard
  can have. Because it scans rather than working from a list, a new file that
  pins a version is covered without touching the script, and it checks
  `awsiotsdk` as well — which had 7 pin sites and no tooling at all.
  Historical prose ("dropped in nwp500-python 9.3.0") records when something
  happened and is deliberately not compared against the current pin.

  `nwp500-python` was defined in 9 places and `awsiotsdk` in 7, kept in sync
  by a script with a hardcoded file list, a prose list in `DEVELOPMENT.md`,
  and a 12-step checklist in `.github/copilot-instructions.md` — four
  hand-maintained copies of the same knowledge, all free to drift. All three
  now point at the scan-based tooling instead of enumerating files.

- **Coordinator test coverage raised from 38% to 95%** (90 new tests). Once
  `coordinator.py` was no longer excluded from the coverage report, it was the
  least-tested module in the integration despite being the largest. The new
  tests cover the paths that decide user-visible behaviour:

  - Retriable vs non-retriable authentication failures. `nwp500-python` marks
    transient network failures retriable, and only non-retriable ones should
    start a reauth flow — otherwise a brief outage nags the user to
    re-authenticate.
  - `async_shutdown` on a half-built coordinator, which is exactly the path
    taken when a first refresh fails and the connection leak fix above runs.
  - The `async_fetch_reservations` waiter lifecycle, including timeout and
    cleanup. `set_reservation` does a read-modify-write against a full-list
    replacement, so a stale or empty read corrupts the schedule.
  - Stored-token restore: valid, expired, and corrupt token data.
  - Unit-system transitions clearing every cache that holds scaled values, so
    a water heater never mixes Celsius and Fahrenheit readings.
  - Device command routing failing closed on an unknown MAC or absent MQTT,
    and TOU commands refusing to send before a controller serial is known.

  Integration-wide coverage is now 85.6%, and the gate is raised from 70% to
  80%.

### Removed
- `validate_hacs.py` and its `tox -e hacs` environment. It was scaffolding for
  getting into HACS; the authoritative `hacs/action` now runs in CI, and
  nothing invoked the local script.
- `custom_components/nwp500/images/navien-icon.png`, which was referenced
  nowhere and shipped to every user.
- `uv.lock`, which was an empty stub — three lines declaring a version and a
  Python floor, locking zero packages — and `pyproject.toml`'s `[build-system]`
  table, which pointed setuptools at something never built (`skipsdist = True`,
  no `[project]`). Both implied this repository is a distributable package; it
  is a Home Assistant custom component that HA loads directly. `pyproject.toml`
  is now purely configuration, which is all it ever was.
- **`NWP500WaterHeater.is_on`**, which Home Assistant never read.
  `WaterHeaterEntity` has no `is_on` property and its `state` is `@final`,
  derived from `current_operation` — so there was no hook to attach it to. The
  power state it computed is already reported correctly in three places:
  `current_operation` maps `POWER_OFF` to `"off"`, `switch.<device>_power`
  implements the same check where `is_on` is real API, and the component-status
  fields it fell back on (`dhw_use`, `comp_use`, `heat_upper_use`,
  `heat_lower_use`) are each already binary sensors.

  Those fallbacks were also wrong on their own terms: they tested whether a
  heating component was *currently running*, which is activity rather than
  power state, so a powered-but-idle device would have reported `False`.

## [0.18.0] - 2026-08-05

### Changed
- **Upgraded `nwp500-python` from 9.2.1 to 9.3.0**, which corrected a unit-scale
  error in the tank energy fields and renamed them to match what they actually
  measure. Both old fields were removed outright rather than aliased, so the
  entities built on them are replaced:

  | Removed entity | Replacement | Meaning |
  | --- | --- | --- |
  | Total Energy Capacity | Full Recovery Energy | Energy to recover a fully depleted tank to the current setpoint |
  | Available Energy Capacity | Energy to Setpoint | Energy needed to bring the tank from its current temperature up to the setpoint |
  | — | Usable Energy *(new, enabled by default)* | Energy drawable from the tank as useful hot water |

  **Reported values are now 2.5x smaller.** The previous numbers were wrong, not
  the new ones. Any history, statistics, or energy dashboard configuration built
  on the old entities is off by that factor; rescale it by 0.4 or discard it.

  Only Usable Energy behaves like a state of charge. The other two are both
  measured from the setpoint, so they move when the setpoint moves even though
  the water in the tank does not — which is why the `energy_storage` device class
  now applies to Usable Energy alone. Full Recovery Energy and Energy to Setpoint
  remain disabled by default.
- **Eight status flags can now report `Unknown` instead of `Off`**: `Operation
  Busy`, `Compressor Running`, `Anti-Legionella Enabled`, `Anti-Legionella Cycle
  Running`, `Upper Electric Heating Element`, `Lower Electric Heating Element`,
  `Air Filter Alarm Enabled`, and `Recirculation Reservation Active`. The device
  encodes these as unknown/off/on, and the library previously collapsed unknown
  to off. Automations that treat these as strictly on/off should account for the
  unknown state.

### Fixed
- **Stale energy entities are removed on upgrade**: the two entities whose
  backing device fields no longer exist are deleted from the entity registry at
  setup instead of lingering as permanently unavailable.

## [0.17.1] - 2026-07-30

### Fixed
- **MQTT failed to connect after Home Assistant upgraded the AWS SDK**:
  `manifest.json` requested `awsiotsdk>=1.29.0`, so Home Assistant installed
  whatever was newest. When `awsiotsdk` 1.31.0 was published (2026-07-24) it
  was installed *during* a Home Assistant startup, seconds before the
  integration connected. The process already held modules from the previous
  `awscrt`, so newly imported code read attributes the old classes did not
  define, and MQTT setup failed with:

      MQTT connection failed: 'ClientTlsContext' object has no attribute
      '_certificate_source'

  The integration then silently dropped to API-only mode and stayed there
  until Home Assistant was restarted. Pins `awsiotsdk==1.31.0`, which in turn
  pins `awscrt==0.36.1` exactly, so the AWS SDK now only changes when this
  integration changes it — never mid-session. No code changes were needed to
  adopt 1.31.0; the integration does not use the `awsiotsdk` API directly.
- **Unclear error when the AWS SDK is upgraded mid-session**: an
  `AttributeError` raised while connecting is now reported as what it
  actually is — a stale-module condition that only a restart clears — instead
  of surfacing a bare attribute error with no indication of what to do.
  Genuine connection failures keep their existing wording.
- **Release tooling documentation pointed at a tool that cannot run**:
  `.bumpversion.cfg` declared `current_version = 0.2.2` while the published
  version was `0.16.2`, so `bump2version` computed the wrong next version and
  then aborted with `VersionNotFoundException` because `"version": "0.2.2"`
  no longer appears in `manifest.json`. Two of its three file rules were
  broken independently of that: the `README.md` rule searched for a
  `**Version**:` line that does not exist, and the `CHANGELOG.md` rule
  renamed the previous release's heading instead of adding a new section —
  the likely cause of the corrupted `## [## [0.2.2]] - 2026-02-08 -
  2026-02-08` heading in this file. Meanwhile `DEVELOPMENT.md` presented
  `bump2version` as "the recommended way to release" and never mentioned
  `scripts/release.sh`, the script that actually performs releases. Removes
  `.bumpversion.cfg` and the unused `bump2version` dependency, and rewrites
  the release documentation around `scripts/release.sh`.
- **Library upgrade documentation described a manual checklist**: adopting a
  new `nwp500-python` version means editing eight files, and
  `scripts/update_nwp500_version.py` already automates all of them. The docs
  in `DEVELOPMENT.md` and `.github/copilot-instructions.md` listed the files
  to edit by hand without mentioning the script, which is how the 9.2.1
  adoption missed the install hint in `coordinator.py` and left the two
  runtime error paths naming different versions. Both now lead with the
  script. Also corrects a stale `[testenv:pyright]` reference to
  `[testenv:basedpyright]`.
- **Corrupted changelog headings**: repaired
  `## [## [0.2.2]] - 2026-02-08 - 2026-02-08`, which is the v0.2.0 release
  (published 2026-02-08), and removed a duplicated `## [0.15.4]` heading.

## [0.17.0] - 2026-07-30

### Added
- **Programmed schedules readable as entity state**: the reservation and TOU
  schedules were only reachable as in-process coordinator dicts and one-shot
  `nwp500_reservations_updated` / `nwp500_tou_updated` bus events, so an
  external scheduler had to run a WebSocket request/event dance and could not
  poll them like normal state. Adds two diagnostic sensors per device,
  **Reservation Schedule** and **TOU Schedule**, whose state is the number of
  programmed entries and whose attributes carry the program itself:
  - `entries` — the raw entries as the device reports them
  - `enabled` — whether the schedule system is switched on at the device
  - `schedule_hash` — a stable, order-independent hash of the program, so a
    consumer can check desired-vs-programmed with one comparison instead of
    diffing entries. Mirrors `ReservationSchedule.canonical()` in
    nwp500-python.

  The state is `None` until the schedule has been read, keeping "not fetched
  yet" distinct from "device has no entries". The schedules are also
  re-requested every `SCHEDULE_REFRESH_CYCLES` (40) coordinator updates —
  roughly every 20 minutes at the default interval — so the exposed state
  reflects changes made outside Home Assistant, in addition to the existing
  refresh after each write. Implements
  [issue #103](https://github.com/eman/ha_nwp500/issues/103).

### Fixed
- **Reservation and vacation service documentation corrected**: three
  descriptions contradicted the code or the library. The `update_reservations`
  `reservations` field documented `enable (1=enabled, 2=disabled)`, which is
  inverted — the device bool convention is `2=on, 1=off`
  (`ReservationEntry.enabled` is `enable == 2`), as the service's own
  validation message already said. `set_reservation` claimed the device
  supports "up to 7 reservation entries" while the library documents ~16.
  `set_vacation_days` described a 1-365 day range while its own field
  description, selector and validator all cap at 30, which is what the library
  enforces. Also synchronized `services.yaml` with `strings.json` and
  `translations/en.json`, which had drifted independently: six `entity_id`
  fields were missing from the strings files entirely, two service
  descriptions were truncated, and the TOU `periods` description had lost its
  field-by-field key list. Adds tests pinning the three files together so they
  cannot drift again. Fixes
  [issue #105](https://github.com/eman/ha_nwp500/issues/105).
- **`set_reservation` could wipe every reservation on the device**: the
  service does a read-modify-write against the cached reservation schedule,
  but the write is a full-list replacement at the protocol level. When the
  schedule had never been fetched the cache was empty, and the handler only
  logged a warning before pushing a single-entry list — replacing every
  reservation the device held. It now fetches the schedule and waits for the
  device's response first, and raises an error rather than writing if the
  schedule cannot be read. Adds `NWP500DataUpdateCoordinator.async_fetch_reservations()`,
  which requests the schedule and awaits the reply, since
  `async_request_reservations()` only publishes the request.
- **`set_reservation` was append-only despite its name**: documented as
  "create or update", the handler only appended, so repeating a call — or
  programming a different mode at a day and time already scheduled —
  accumulated conflicting entries with no way to update one in place. An
  entry occupying the same slot (same `week` bitfield, hour and minute) is
  now replaced.
- **`set_reservation` forced the device's reservation system on**: the
  handler passed a hardcoded `enabled=True` to the full-list write, so
  adding or updating a single entry silently re-enabled the schedule-wide
  reservation switch on a device where it had been turned off. That switch
  (`reservation_use`) is separate from this service's entry-level `enabled`
  field, and is now preserved from the device's own reported state. Fixes
  [issue #104](https://github.com/eman/ha_nwp500/issues/104).
- **`configure_tou_schedule` rejected Sunday and every-day periods**: the
  service validated each period's `week` bitfield with `Range(min=0, max=127)`,
  which excludes bit 7 (Sunday = 128) and therefore every Sunday-inclusive
  mask, including "every day" = 254. TOU uses the same weekday bitfield as
  reservations (`Sun=128..Sat=2`), and the reservation validator in the same
  file already allowed `0-254`. Raised the TOU bound to match, added the same
  explanatory message, and corrected the `services.yaml` field description,
  which also documented `0-127`. Fixes
  [issue #106](https://github.com/eman/ha_nwp500/issues/106).
- **CI: ruff 0.16.0 format check**: The `ruff` tox environment declared
  `ruff>=0.1.0`, so CI floated to whatever ruff had most recently released.
  ruff 0.16.0 began formatting fenced code blocks inside Markdown, which broke
  the `Lint (ruff)` job on every pull request: two ```` ```python ```` blocks in
  `scripts/README.md` are illustrative listings of deprecated API names with
  deliberately aligned trailing comments, not runnable code. Retags those two
  blocks as ```` ```text ```` so the formatter leaves the alignment alone, and
  raises the floor to `ruff>=0.16.0` so a local run cannot silently pass with an
  older ruff than CI uses.
- **Declared Home Assistant floor raised to 2026.3.0**: `hacs.json` declared
  `2025.1.0`, but the integration ships PEP 758 parenthesis-less multi-type
  `except` clauses (e.g. `except CannotConnect, InvalidAuth:`) in nine modules.
  That syntax is Python 3.14 only, which means Home Assistant 2026.3 or newer;
  on anything older every one of those modules fails to import with a
  `SyntaxError`, so users on 2025.x through 2026.2 would install a broken
  integration from HACS. Raises the declared floor to `2026.3.0` and corrects
  the contradictory "Requires Home Assistant 2025.1+ (Python 3.14)" module
  docstring, the `homeassistant>=2025.1.0` development pin, and the stale
  Python 3.12/3.13 references in the development and CI docs. Raised in
  [hacs/default#6988](https://github.com/hacs/default/pull/6988).
- **Dev container could not run the integration**: `.devcontainer/Dockerfile`
  built on `python:3.13`, so the "Recommended" development path could not
  import the integration's Python 3.14-only syntax at all. Bumped to
  `python:3.14` and corrected the dev container's stale
  `homeassistant>=2024.1.0` package list. Also aligned the `homeassistant`
  floor in the mypy/basedpyright tox environments with the declared HACS
  minimum, and corrected the CI/development docs, which described a
  `tox -e pyright` environment that does not exist (the env and CI job are
  both `basedpyright`) and listed a Python 3.12/3.13 job matrix that no longer
  matches `.github/workflows/ci.yml`.

### Changed
- **Library Dependency: nwp500-python**: Upgraded to
  [9.2.1](https://github.com/eman/nwp500-python/releases/tag/v9.2.1). No
  breaking changes affecting this integration, and no code changes were
  required. Notable changes:
  - Demand response commands are now gated on the `dr_setting_use` capability
    flag ([issue #114](https://github.com/eman/nwp500-python/issues/114)).
    The `nwp500.enable_demand_response` / `nwp500.disable_demand_response`
    services will now fail with "Failed to enable/disable demand response" on
    devices that do not report DR support, instead of silently dispatching a
    command the device ignores. This matches the behavior the integration
    already had for every other capability-gated command (`set_power`,
    `set_dhw_mode`, `set_tou_enabled`, recirculation), so no new handling was
    needed.
  - `set_freeze_protection_temperature` now validates against the device's
    reported `freeze_protection_temp_min`/`freeze_protection_temp_max` and is
    gated on the `freeze_protection_use` capability
    ([issue #112](https://github.com/eman/nwp500-python/issues/112)). This
    integration does not call that command, so there is no impact.
  - Adds opt-in `update_reservations_confirmed()` /
    `configure_tou_schedule_confirmed()` helpers that await the device's
    `rsv/rd`/`tou/rd` echo and return the schedule the device actually holds,
    plus `canonical()` comparison helpers
    ([issue #111](https://github.com/eman/nwp500-python/issues/111)). The
    `update_reservations` and `configure_tou_schedule` services still use the
    fire-and-forget variants and report success once the write is published;
    adopting the confirmed variants is tracked separately.
  - Documentation fix to the `decode_reservation_hex` docstring
    ([issue #113](https://github.com/eman/nwp500-python/issues/113)).
- **Removed unreachable AWS CRT error handling**: Since `nwp500-python` v9.2.0,
  `NavienMqttClient.publish()` no longer lets `awscrt` exceptions escape — a
  clean-session cancellation during reconnection is enqueued in the library's
  command queue and returns normally, and any other AWS CRT failure is wrapped
  in `MqttPublishError`. The integration's own
  `AWS_ERROR_MQTT_CANCELLED_FOR_CLEAN_SESSION` special-casing on the command
  path was therefore dead code and has been removed, along with the
  `get_aws_error_name()` helper. `MqttPublishError` is already covered by the
  existing `MqttError` handler. `AwsCrtError` handling is retained for the
  connect/disconnect path, where the library still propagates it. No functional
  change.

## [0.16.2] - 2026-07-14

### Fixed
- **MQTT reconnection retry loop**: Fixed a critical bug where
  `force_reconnect()` would fail to retry after a transient auth service or
  network error. Previously, when reconnection failed during the initial
  attempt, the method would return instead of rescheduling retries with
  exponential backoff. This caused the integration to become permanently stuck
  disconnected, requiring manual Home Assistant restart to recover. The fix
  converts `force_reconnect()` to loop internally with exponential backoff
  (2s, 5s, 15s, 30s, 60s cap), continuously retrying until successful
  reconnection or task cancellation. This ensures automatic recovery from
  transient auth/network failures. Fixes
  [issue #100](https://github.com/eman/ha_nwp500/issues/100).

## [0.16.1] - 2026-07-14

### Fixed
- **MQTT reconnection rate-limiting bug**: Fixed a critical bug in the
  reconnection rate-limit logic that prevented the integration from recovering
  after MQTT connection failures. When a reconnection attempt was rate-limited
  (< 30 seconds since the last attempt), the timeout counter was incorrectly
  reset to 0, preventing the reconnection threshold from ever being reached
  again. This caused the integration to remain disconnected indefinitely even
  when the MQTT service became available. The fix removes the counter reset
  from the rate-limit case, allowing the counter to accumulate normally so
  reconnection proceeds once the rate-limit interval expires. Fixes
  [issue #100](https://github.com/eman/ha_nwp500/issues/100).

## [0.16.0] - 2026-07-07

### Fixed
- **MQTT reconnect alignment with `nwp500-python` v9.0.0**: The coordinator no
  longer tears down the MQTT client after three disconnected update cycles while
  the library's own hardened internal reconnect loop is already running. Forced
  reconnect remains as a last-resort escape hatch only for repeated
  coordinator-level request timeouts on a connection that still appears up, and
  the integration now listens for the library's `reconnection_failed` event to
  trigger Home Assistant reauth when the internal loop stops permanently.
- **AWS CRT clean-session warning workaround removed**: `nwp500-python` v9.2.0
  fixes [issue #97](https://github.com/eman/nwp500-python/issues/97) upstream:
  `_await_ack()` and the subscribe/unsubscribe acknowledgement waits now
  attach a done callback whenever a shielded AWS CRT future is abandoned, so
  the eventual result/exception is always retrieved and logged at debug level
  by the library instead of leaking to asyncio's global exception handler.
  The coordinator's temporary global asyncio exception-handler
  install/restore machinery (`_nwp500_exception_handler`,
  `_install_exception_handler`, `_restore_exception_handler`, and the shared
  refcount globals) is no longer needed and has been removed.
- **Recirculation Active binary sensor**: Removed the redundant "Recirculation
  Active" binary sensor (`recirculation_use`), which read the same
  `DeviceStatus.recirc_operation_busy` field as the existing "Recirculation
  Operation Busy" sensor and duplicated it with a nonexistent `recirc_use`
  fallback. Use the existing "Recirculation Operation Busy" sensor instead.

### Changed
- **Internal API cleanup / Python 3.14 modernization**: Removed redundant
  `from __future__ import annotations` imports from all
  `custom_components/nwp500/` modules now that this integration is
  Python 3.14-only, updated stale `nwp500-python` version-pinned comments
  to reflect current library behavior, and replaced the auth-client
  shutdown dunder call with the library's public `close()` API. Initial
  auth setup still relies on `NavienAuthClient.__aenter__()` because
  `nwp500-python` does not yet expose a matching public connect/open
  lifecycle method for the coordinator's longer-lived auth session.
- **Library Dependency: nwp500-python**: Upgraded to
  [9.2.0](https://github.com/eman/nwp500-python/releases/tag/v9.2.0). No
  breaking changes affecting this integration. Notable changes:
  - Fixes [issue #97](https://github.com/eman/nwp500-python/issues/97):
    `_await_ack()` in `mqtt/connection.py` and the subscribe/unsubscribe
    acknowledgement waits in `mqtt/subscriptions.py` now attach a done
    callback whenever a shielded AWS CRT future is abandoned due to a
    timeout or cancellation, so its eventual result/exception is always
    retrieved and logged at debug level instead of leaking as an unhandled
    "Future exception was never retrieved" asyncio warning. This obsoletes
    this integration's own global asyncio exception-handler workaround,
    which has been removed (see "Fixed" above).
  - Internal refactors with no behavior change: CLI formatting stacks
    merged behind a single Rich renderer, `mqtt/client.py` slimmed via
    mixins, event-name constants de-duplicated between `events.py` and
    `mqtt_events.py`, and `awscrt` types (e.g. `mqtt.QoS`) wrapped behind a
    library-owned `nwp500.QoS` enum on public MQTT signatures. This
    integration does not use `awscrt.mqtt.QoS` directly, so no code changes
    were required.
- **Library Dependency: nwp500-python**: Upgraded to 9.0.0 (BREAKING). This
  is a major version bump on the library side that trims its public API
  surface and removes dead code; see the
  [full release notes](https://github.com/eman/nwp500-python/releases/tag/v9.0.0)
  for the complete list. Notable changes affecting this integration:
  - Removed the never-raised `TokenExpiredError` exception. The coordinator's
    authentication error handling no longer imports or catches it (the
    remaining `TokenRefreshError`/`AuthenticationError` handling is
    unaffected, since the library never actually raised this class).
  - Numerous bug fixes relevant to this integration's stability: queued
    control commands are now preserved in order and expire after a
    configurable age instead of replaying stale commands after long
    outages; MQTT message dispatch now runs on the event loop instead of
    the AWS CRT network thread, fixing a potential
    `RuntimeError: dictionary changed size during iteration` during
    reconnects; the reconnection loop now survives all library errors
    instead of dying silently on auth/token errors during an outage;
    `error_detected` events are now emitted when the error code changes
    between two non-zero values; and sub-zero Fahrenheit temperature
    conversions are now rounded correctly.
  - No changes were required to this integration's own use of
    `build_reservation_entry`/`build_tou_period`, since it already imports
    them from `nwp500.encoding` rather than the removed top-level
    re-exports.
- **Water heater mode enums**: Replaced duplicated magic-number protocol values
  with `nwp500.enums.CurrentOperationMode` / `DhwOperationSetting` members and
  consolidated DHW mode-to-state translation so the water heater entity and its
  extra state attributes share one base mapping while preserving the vacation
  restore behavior.

## [0.15.5] - 2026-06-15

### Changed
- **Library Dependency: nwp500-python**: Upgraded to 8.1.3. Fixes a
  thread-safety bug in `on_connection_resumed` where `Task.cancel()` was called
  directly from an AWS IoT SDK background thread. When the event loop was busy,
  the cancellation could be silently dropped, leaving a stale
  `_reconnect_with_backoff` task that would complete its sleep and tear down an
  otherwise healthy connection — restarting the
  disconnect → reconnect → `AWS_ERROR_MQTT_UNEXPECTED_HANGUP` cycle. See
  [nwp500-python PR #89](https://github.com/eman/nwp500-python/pull/89).

## [0.15.4] - 2026-06-05

### Fixed
- **MQTT reconnection recovery loop**: The `force_reconnect` method was updating `_last_reconnect_time` before attempting setup, which prevented the integration from retrying failed reconnections. If setup failed, the rate-limiting check in the coordinator would see the recent timestamp and block further attempts for 30 seconds, keeping the device stuck in a disconnected state. Now `_last_reconnect_time` is updated only after successful setup, allowing retries on failed attempts while still preventing excessive reconnect attempts on success.

## [0.15.3] - 2026-05-25

### Fixed
- **MQTT client ID conflict**: All HA instances authenticated with the same Navien account previously shared the same MQTT client ID (`navien-ha-{user_seq}`). AWS IoT Core only allows one active connection per client ID, so running more than one instance (e.g. production + local dev) caused a continuous ping-pong of disconnections. The client ID now incorporates the HA installation's unique instance UUID: `navien-ha-{user_seq}-{ha_uuid[:8]}`, making it stable across restarts and unique per installation.
- **MQTT subscriptions lost after auto-reconnect**: When the AWS IoT SDK reconnected internally before the integration's own reconnect logic fired, `session_present=False` was reported but no `resubscribe_all()` was called — leaving the client connected but with zero active topic subscriptions. Device status updates stopped flowing silently until a forced full reconnect occurred. Fix pending release in `nwp500-python` (see [fix/mqtt-resubscribe-on-session-lost](https://github.com/eman/nwp500-python/tree/fix/mqtt-resubscribe-on-session-lost)).
- **Persistent MQTT session**: Changed `clean_session` from `True` (library default) to `False`. Combined with the now-unique stable client ID, the AWS IoT broker resumes the existing session on reconnect (`session_present=True`), so subscriptions are preserved server-side and `AWS_ERROR_MQTT_CANCELLED_FOR_CLEAN_SESSION` errors are eliminated.

### Changed
- **Library Dependency: nwp500-python**: Upgraded to 8.1.2

## [0.15.2] - 2026-05-18

## [0.15.1] - 2026-05-16

### Changed
- **Library Dependency: nwp500-python**: Upgraded from v8.0.0 to v8.1.0.
  - **v8.1.0 (2026-05-16)**: Multiple bug fixes — see [release notes](https://github.com/eman/nwp500-python/releases/tag/v8.1.0)

## [0.15.0] - 2026-05-15

## [0.14.5] - 2026-05-13

### Changed
- **Library Dependency: nwp500-python**: Upgraded from v7.4.10 to v8.0.0 (stable release).
  - **v8.0.0 (2026-05-13)**: Official stable release — see [release notes](https://github.com/eman/nwp500-python/releases/tag/v8.0.0)
- **Library Dependency: awsiotsdk**: Upgraded to `>=1.29.0`.

## [0.14.4] - 2026-04-14

### Fixed
- **README**: Corrected stale version number (was showing 0.3.0, now reflects current version)

### Changed
- **CI**: Removed `ignore: brands` from HACS validation workflow — brand assets are now provided via `custom_components/nwp500/brand/` directory

## [0.14.3] - 2026-04-13

### Changed
- **Brand images**: Further refinements and quality improvements to `icon.png` and `logo.png`

## [0.14.2] - 2026-04-13

### Added
- **Brand images**: Added `brand/` directory with `icon.png` (256×256) and `logo.png` (1616×225 wordmark) for Home Assistant 2026.3+ local brand image support in custom components

### Changed
- **Library Dependency: nwp500-python**: Upgraded from 7.4.8 to 7.4.10
  - **7.4.10 (2026-04-13)**: Loosened `pydantic` requirement from `>=2.12.5` to `>=2.0.0` for Home Assistant compatibility
  - **7.4.9 (2026-04-13)**: Bug fixes — see [release notes](https://github.com/eman/nwp500-python/releases/tag/v7.4.9)
- **Tooling**: ruff, mypy, and pyright configs updated to target Python 3.14
- **CI**: Bumped `actions/upload-artifact` from 5 to 7, `codecov/codecov-action` from 5 to 6, `softprops/action-gh-release` from 2 to 3

### Fixed
- **Away mode toggle**: UI toggle now correctly activates vacation mode for 1 day via `set_vacation_days(days=1)` — previously called `set_dhw_mode(mode=5)` without the required `vacation_days` parameter, causing the command to be silently ignored by the device
- **Away mode heating mode display**: The UI no longer switches to `eco` when vacation mode is activated; the previous heating mode is preserved and restored when away mode is turned off
- **Away mode restore**: `async_turn_away_mode_off` validates the stored pre-vacation mode, warns and falls back to `eco` if unmapped, and clears state only after the restore call
- **MQTT callbacks**: `add_done_callback` lambdas now guard against `CancelledError` before inspecting `f.exception()`
- **Recirculation mode**: `set_recirculation_mode` now logs an error when the required `mode` kwarg is missing instead of silently no-opping
- **Blueprint fixes**: `nwp500_away_mode` — fixed person-list expansion, corrected `energy_saver` → `eco`, vacation days capped at 30; `nwp500_solar_boost` / `nwp500_demand_response` — minor value corrections
- **Service schema**: `set_vacation_days` range corrected to 1–30 days (was 1–365)

## [0.14.0] - 2026-04-13

### Added
- **5 new device control services**:
  - `enable_demand_response`: Enable participation in utility demand response programs
  - `disable_demand_response`: Disable utility demand response participation
  - `reset_air_filter`: Reset the air filter maintenance timer after cleaning/replacement
  - `set_recirculation_mode`: Set recirculation pump mode (Always On / Button / Schedule / Temperature Triggered) with a labeled dropdown UI
  - `trigger_recirculation`: Manually trigger the recirculation pump hot button
  - All new services support both `device_id` and `entity_id` target selection
- **4 new automation blueprints** (in `blueprints/automation/`):
  - `nwp500_solar_boost`: Switch to High Demand mode when solar generation exceeds a configurable threshold; revert to Eco when it drops
  - `nwp500_away_mode`: Activate vacation mode when all tracked household members leave; restore normal mode on return
  - `nwp500_leak_alert`: Send a notification and optionally power off the water heater when a moisture/flood sensor triggers
  - `nwp500_demand_response`: Enable/disable demand response via a binary sensor (utility signal) or a scheduled time window

### Changed
- **Library Dependency: nwp500-python**: Upgraded from 7.4.8 to 7.4.10
  - **7.4.10 (2026-04-13)**: Loosened `pydantic` requirement from `>=2.12.5` to `>=2.0.0` for Home Assistant compatibility
  - **7.4.9 (2026-04-13)**: Bug fixes and dependency updates
    - Fixed timezone-naive datetime in token expiry checks (uses `datetime.now(UTC)` throughout)
    - Fixed vacation mode sent wrong MQTT command (`set_vacation_days()` now uses correct `DHW_MODE` command; valid range corrected to 1–30 days)
    - Fixed duplicate AWS IoT subscribe calls on reconnect
    - Fixed anti-legionella set-period state preservation (no longer re-enables when feature is off)
    - Fixed subscription state lost after failed resubscription
    - Fixed unit system detection returning `None` on timeout
    - Fixed once-listener becoming permanent with duplicate callbacks
    - Fixed auth session leaked on client construction failure
    - Bumped minimum dependency versions: `aiohttp>=3.13.5`, `awsiotsdk>=1.28.2`
    - See [release notes](https://github.com/eman/nwp500-python/releases/tag/v7.4.9) for full details
- **Service schemas**: `set_vacation_days` and `configure_tou_schedule` now accept `entity_id` in addition to `device_id` (consistent with all other services)
- **Recirculation mode UI**: `set_recirculation_mode` service now shows a labelled select dropdown instead of a plain number field
- **MQTT command logging**: All `send_command()` dispatches now emit a unified debug log entry
- **Water heater refactor**: Extracted `_control_device()` helper in `water_heater.py`, eliminating repeated boilerplate across `set_temperature`, `set_operation_mode`, `turn_away_mode_on`, and `turn_off`

### Fixed
- **README version badge**: Updated from 0.2.2 to 0.3.0
- **Energy capacity sensor classification**: `total_energy_capacity` and `available_energy_capacity` corrected from `device_class=energy / state_class=total` to `device_class=energy_storage / state_class=measurement` — these represent current stored energy (fluctuates), not a cumulative counter
- **Coordinator null guard**: Added `if not coordinator.data:` check before iterating device keys during service resolution, preventing a crash when coordinator data is not yet populated
- **Sensor telemetry None guards**: MQTT request/response count sensors now use `.get()` with a fallback of 0 instead of direct dict access, preventing `KeyError` on uninitialized telemetry
- **Thread safety — connection interruptions**: `_connection_interruptions` changed from a plain `list` to `deque(maxlen=20)`, making it safe for MQTT callback threads and eliminating the manual truncation loop
- **Private attribute access**: `coordinator.py` now uses the public `mqtt_manager.last_reconnect_time` property instead of accessing `_last_reconnect_time` directly
- **Silent Future exceptions**: `asyncio.run_coroutine_threadsafe()` calls in MQTT callbacks now attach `.add_done_callback()` error handlers so exceptions are logged rather than silently discarded
- **MAC address tracking**: `_tracked_mac_addresses` changed from `list` to `set` for O(1) membership checks and to prevent duplicate subscriptions
- **Local import hoisting**: Repeated local imports of `UnitOfTemperature` and temperature constants inside function bodies moved to module level in `__init__.py`

## [0.3.0] - 2026-02-21

### Added
- **Custom Lovelace Cards**: Two bundled custom frontend cards served automatically by the integration
  - `nwp500-schedule-card`: Visual weekly schedule editor for managing heating reservations
  - `nwp500-visual-card`: Visual status card showing current device state and temperatures
  - Cards are registered as Lovelace resources automatically — no manual resource configuration needed
- **Time of Use (TOU) Services**: Added two new services for managing TOU schedules
  - `configure_tou_schedule`: Configure time-based rate periods (up to 16 periods)
  - `request_tou_settings`: Request current TOU configuration from device
- **Vacation Days Service**: Added `set_vacation_days` service to configure vacation mode duration
- **Entity ID support for services**: All services now accept either `device_id` or `entity_id` to identify the target device
- **MQTT subscription handling**: Enhanced coordinator to handle TOU/reservation response subscriptions

### Changed
- **Library Dependency: nwp500-python**: Upgraded from 7.4.6 to 7.4.8
  - **7.4.8 (2026-02-21)**: Reservation CRUD helpers
    - Added `fetch_reservations()`, `add_reservation()`, `delete_reservation()`, `update_reservation()` to `nwp500.reservations`
    - See [release notes](https://github.com/eman/nwp500-python/releases/tag/v7.4.8) for full details
- **Read-modify-write for reservations**: `set_reservation` now reads the current schedule and appends entries rather than replacing the full list
- **Service schema improvements**: Converted TOU service parameters from camelCase to snake_case for consistency with Home Assistant conventions
- **Auto-refresh behavior**: Reservation services (`set_reservation`, `update_reservations`, `clear_reservations`) now automatically request current state after successful writes
- **Service log messages**: Updated to "Registered NWP500 services" for clarity

### Fixed
- **State attribute conflict**: Renamed `state` extra attribute to `state_province` to avoid conflicts with Home Assistant's reserved `state` concept. The `state` key conflicted with MQTT integration where `state` refers to entity value, not geographic location.
- **Import cleanup**: Removed unused `DEVICE_TYPE_WATER_HEATER` import from mqtt_manager.py
- **TOU validation**: Added max 16 period validation to TOU schedule configuration
- **Code formatting**: Fixed ruff formatting issues

## [0.2.2] - 2026-02-15

### Changed
- **Library Dependency: nwp500-python**: Upgraded from 7.4.5 to 7.4.6
  - **7.4.6 (2026-02-13)**: Bug fixes and security improvements
    - Fixed `div_10()`/`mul_10()` converter consistency for all input types
    - Fixed reservation decoding out-of-bounds access
    - MQTT client now resubscribes to all topics after reconnection
    - Fixed subscription leak in `wait_for_device_feature()`
    - Prevents duplicate callback registration in subscription manager
    - `MqttCommandQueue` now raises on `QueueFull` instead of silently dropping
    - Removed hardcoded "GPM" unit from `recirc_dhw_flow_rate`; unit is now dynamic based on unit system
    - Fixed temperature rounding in `RawCelsius` Fahrenheit conversion
    - `is_metric_preferred()` now returns `False` instead of `None` when no unit system is set
    - Security: Redacted MQTT topics in subscription manager logging

### Fixed
- **Falsy value checks in MQTT commands**: Fixed `mqtt_manager.py` where `if temp:` / `if mode:` / `if days:` would incorrectly skip commands when value was `0`. Changed to explicit `is not None` checks.
- **Hardcoded flow rate unit**: Changed `recirculation_dhw_flow_rate` sensor from hardcoded "GPM" to dynamic unit from library, matching 7.4.6's unit-system-aware flow rate metadata.
- **Raw enum serialization**: Water heater extra state attributes now serialize enum values to strings instead of storing raw enum objects.
- **Timestamp precision**: Diagnostic sensor `connected_duration_seconds` now uses `time.time()` instead of `datetime.now().timestamp()` for correctness.

## [0.2.0] - 2026-02-08

### Changed
- **Unit System Synchronization**: Fixed temperature and flow rate unit conversions to properly respect Home Assistant's configured unit system
- **Code Quality**: Improved type safety and resource management

## [0.1.10] - 2026-01-26

### Changed
- **Library Dependency: nwp500-python**: Upgraded from 7.3.1 to 7.4.5
  - **7.4.5 (2026-01-26)**: Unit-aware fixes and temperature conversion improvements
    - Implemented unit-aware logic to resolve temperature conversion issues
    - Refactored water_heater and number platforms to use library-provided unit-aware values
    - Removed manual unit conversions and fallback logic
    - Removed device_class from differential temperature sensors to prevent incorrect offset application
    - Updated reservations to use unit-agnostic temperature parameter
    - Improved consistency in unit handling between Home Assistant and library

## [0.1.7] - 2026-01-25

### Fixed
- **MQTT Token Stale Error**: Fixed hanging integration caused by stale/expired tokens during MQTT client initialization
  - Ensured tokens are refreshed BEFORE creating the MQTT client, preventing "Tokens are stale/expired" errors
  - Resolves repeated MQTT connection failures and integration hang-ups after Home Assistant restart
  - Integration now properly refreshes authentication tokens before attempting MQTT connection

### Changed
- **Code Quality Improvements**: Enhanced type safety and resource management
  - Replaced generic `Any` type hints with proper `Device` types across all entity classes (`water_heater.py`, `switch.py`, `sensor.py`, `number.py`, `binary_sensor.py`, `entity.py`)
  - Improved code organization by centralizing mode mappings in `const.py` module, eliminating duplicate `MODE_TO_DHW_ID` definitions
  - Better type checking with explicit `Device` types instead of generic `Any` for improved IDE support and error detection

### Refactored
- **Service Handler Architecture**: Refactored service handlers from nested functions into testable `NWP500ServiceHandler` class
  - Improves testability and maintainability
  - Cleaner separation of concerns from integration setup logic
  - Easier to mock and test service handler behavior
- **Performance Optimization**: 
  - Added O(1) device lookup cache in `coordinator.py` to replace O(n) list iterations for faster device lookups
  - Replaced manual list management with `collections.deque(maxlen=20)` for timeout history tracking
  - Automatic circular buffer behavior without manual truncation logic
  - Reduces performance overhead of timeout history operations

## [0.1.9] - 2026-01-25

### Changed
- **Code Cleanup**: Removed temporary MQTT token refresh workaround from `mqtt_manager.py`
  - Workaround was replaced by proper library fix in nwp500-python 7.3.1
  - Library now handles token validation in `connect()` instead of requiring pre-validation
  - Simplifies integration code and eliminates redundant token refresh logic

## [0.1.8] - 2026-01-25

### Changed
- **Library Dependency: nwp500-python**: Upgraded from 7.2.3 to 7.3.1
  - **7.3.1 (2026-01-25)**: Removed strict token validity check from `NavienMqttClient.__init__()`, defers validation to `connect()` - resolves MQTT client creation with restored/expired tokens
  - **7.3.0 (2026-01-19)**: Dynamic Unit Conversion feature - all temperature, flow, and volume measurements now automatically convert based on user's region preference (Metric/Imperial)
    - Temperature fields convert between Celsius and Fahrenheit
    - Flow rate fields convert between LPM and GPM
    - Volume fields convert between Liters and Gallons
    - New `get_field_unit()` method to retrieve correct unit suffix for any field
    - New `unit_system` parameter on MQTT/API clients for explicit Metric/Imperial override
  - See [nwp500-python 7.3.0 Release Notes](https://github.com/eman/nwp500-python/releases/tag/v7.3.0) for complete unit conversion documentation

### Fixed
- **Authentication Error Handling**: Fixed false reauth prompts when network errors occur during authentication
  - Network errors during startup no longer trigger unnecessary reauthentication flows
  - Only genuine credential failures now prompt users to re-authenticate
  - Leverages `retriable` flag from nwp500-python v7.2.3 for intelligent error differentiation
- **Type Checking Configuration**: Fixed JSON syntax errors and editor configuration issues
  - Removed trailing commas from `pyrightconfig.json` for valid JSON
  - Added `stubPath` configuration pointing to valid directory
  - Created `.zed/settings.json` for proper Zed editor integration
  - Resolves editor complaints about missing typings directory

### Changed
- **Code Quality**: Simplified error handling logic by removing unnecessary hasattr checks
  - Direct access to `retriable` attribute makes code intention clearer
  - Improved maintainability with explicit dependency on nwp500-python v7.2.3+
- **Type Checking**: Migrated from Pyright to Basedpyright for faster, more robust type checking
  - Updated `.github/workflows/ci.yml` to use basedpyright instead of pyright
  - Faster type checking in CI pipeline without sacrificing accuracy
  - Better alignment with modern Python tooling ecosystem

## [0.1.5] - 2025-12-28

### Added
- **Full HACS Validation**: Enabled strict `hacsjson` and `integration_manifest` checks in CI pipeline
- **Enhanced Metadata**: Added `loggers` to `manifest.json` and improved `hacs.json` for better store visibility

### Changed
- **Updated to Python 3.13+**: Minimum Python version is now 3.13 (supports 3.13 and 3.14)
- **Updated to Home Assistant 2025.1.0+**: Aligned with latest Home Assistant requirements
- **Repository Visibility**: Switched to Public repository to support HACS validation and publication
- **Cleaned up Metadata**: Standardized `manifest.json` key order and removed unsupported fields to pass Hassfest validation

### Removed
- **Legacy Diagnostics**: Removed periodic background file writing to config directory
  - Background I/O removed to reduce disk wear and follow modern integration standards
  - Diagnostic data remains fully accessible via Home Assistant's native "Download Diagnostics" feature

## [0.1.4] - 2025-12-27

## [0.1.3] - 2025-12-27

### Added
- **Tank Volume Sensor**: New sensor displays tank capacity in gallons
  - Shows 50, 65, or 80 gallons based on device model
  - Enabled by default for easy visibility
  - No entity category (static device characteristic, not config/diagnostic)
  - Uses VolumeCode enum from nwp500-python v7.2.0
- **New Recirculation Sensors**: Added missing recirculation system sensors from nwp500-python v7.2.0
  - Recirculation Model Type Code - identifies installed recirculation hardware
  - Recirculation Software Version - recirculation controller firmware version
  - Recirculation Minimum Temperature - lower temperature limit for recirculation loop
  - Recirculation Maximum Temperature - upper temperature limit for recirculation loop
  - All recirculation sensors are disabled by default

### Changed
- **Updated to nwp500-python v7.2.0**: Adopted latest library version
  - No breaking changes affecting this integration (class renames were internal to library)
  - Enhanced VolumeCode enum provides better tank capacity identification
  - New temperature conversion classes improve type safety (internal to library)
  - See [nwp500-python v7.2.0 release notes](https://github.com/eman/nwp500-python/releases/tag/v7.2.0)

## Previous Releases

### Added (from v7.1.0)
- **New v7.1.0 Control Services**: Exposed new device control commands from nwp500-python v7.1.0
  - `nwp500.enable_demand_response` / `nwp500.disable_demand_response` - Utility demand response participation
  - `nwp500.reset_air_filter` - Reset air filter maintenance timer
  - `nwp500.set_vacation_days` - Configure vacation mode duration (1-365 days)
  - `nwp500.set_recirculation_mode` - Control recirculation pump mode (1-4)
  - `nwp500.trigger_recirculation` - Manual recirculation pump hot button trigger
  - All services support device selector for easy automation

### Changed
- **BREAKING: nwp500-python v7.1.0 API changes**: Updated MQTT control method calls to use `.control` property
  - All device control methods now accessed via `mqtt_client.control.method_name()`
  - Updated `request_device_status()`, `request_device_info()`, and all control commands
  - Periodic request methods consolidated to `start_periodic_requests()` with `PeriodicRequestType` enum
  - Required to support new capability checking system in library v7.1.0
- **Python 3.13+ match/case statements**: Refactored command dispatcher to use modern pattern matching
  - Replaced long if/elif chains with match/case for cleaner code
  - Leverages Python 3.13 structural pattern matching (PEP 634)
- **Python 3.13-3.14 optimizations**: Updated to leverage latest Python performance improvements
  - Dictionary operations benefit from 10-15% faster lookups and comprehensions
  - Improved function call performance reduces coordinator overhead
  - Native type hints (`X | Y`) instead of `Union[X, Y]`
  - `datetime.UTC` instead of `timezone.utc`
- **Updated Python target**: Ruff target-version set to `py313`
- **Dropped Python 3.12**: Removed py312 from test matrix, focusing on Python 3.13+
- **Removed Python 3.14**: Removed py314 from test matrix; pydantic-core lacks prebuilt wheels for Python 3.14

## [0.1.2] - 2025-12-18

### Added
- **MQTT Diagnostics**: New diagnostics support for troubleshooting connection issues
  - `MqttDiagnosticsCollector` integration for connection drop tracking
  - Home Assistant native diagnostics protocol support via `diagnostics.py`
  - Periodic diagnostic exports to Home Assistant config directory
  - Connection state tracking and event recording
- **Reservation Scheduling**: New services for managing programmed temperature/mode schedules
  - `nwp500.set_reservation`: Create a single reservation entry with user-friendly parameters
  - `nwp500.update_reservations`: Replace all reservations with a new set (advanced)
  - `nwp500.clear_reservations`: Remove all reservation schedules
  - `nwp500.request_reservations`: Request current reservation data from device
- Reservations allow automatic mode and temperature changes at scheduled times
- Supports up to 7 reservation entries per device
- Comprehensive test coverage for diagnostics module (10 new tests)

### Changed
- **BREAKING**: Minimum Home Assistant version now 2025.1.0 (Python 3.12+ required)
- **BREAKING**: Dropped support for Python 3.10 and 3.11
- Updated nwp500-python dependency to 6.1.1
- Updated awsiotsdk minimum version to 1.27.0
- Modernized codebase with Python 3.12 features (match/case statements)
- CI now runs on Python 3.12 and 3.13
- Test coverage increased to 82.71%

## Library Dependency: nwp500-python

This section tracks changes in the nwp500-python library that this integration depends on.

### v8.1.1 (2026-05-18)

#### Fixed
- **MQTT reconnection storm**: Two race conditions caused dozens of concurrent
  `_active_reconnect` calls within milliseconds, each tearing down the
  connection the previous one just established.
  - Stale `on_connection_interrupted` callbacks queued via
    `run_coroutine_threadsafe` could fire after `on_connection_resumed`
    cancelled `_reconnect_task` (setting it to `None`), bypassing the
    task-existence guard and spawning a new backoff loop against a healthy
    connection. Both `on_connection_interrupted` and `_start_reconnect_task`
    now check `is_connected()` before starting any reconnection.
  - Closing the old connection inside `_active_reconnect` / `_deep_reconnect`
    fired `_on_connection_interrupted_internal` from a background thread,
    queuing another reconnect that would tear down the brand-new connection.
    A boolean `_actively_reconnecting` flag (always cleared in `finally`)
    suppresses the reconnection-handler delegation during intentional teardown.

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v8.1.1

### v8.1.0 (2026-05-16)

#### Fixed
- **MQTT connection flapping after reconnect**: Old `MqttConnection` was never closed before creating a replacement, eventually causing two connections on the same client ID — AWS IoT would kick one off, triggering an infinite reconnect loop. Fixed by adding `MqttConnection.close()` and calling it in both `_active_reconnect()` and `_deep_reconnect()`.
- **Thread-safety race in `ensure_device_info_cached`**: `future.done()` check and `future.set_result()` were running on the AWS SDK thread without synchronisation. Both operations now execute atomically inside a `call_soon_threadsafe` callback.
- **ZeroDivisionError when `deep_reconnect_threshold` is 0**: Config validation now clamps the threshold to a minimum of 1.
- **Reconnect counter never incremented**: `total_reconnect_attempts` always reported 0; counter is now incremented on each `on_connection_interrupted` event.
- **`shortest_session_seconds` not JSON-serialisable**: `float('inf')` initial value replaced with `None` so diagnostics serialise correctly before any session completes.
- **`wait_for()` future not bound to running loop**: Used `asyncio.get_running_loop().create_future()` instead of bare `asyncio.Future()`.
- **Reservation temperature validation was US-only**: Validation now uses the active unit system — 35–65 °C in metric mode, 95–150 °F in US mode. Celsius users no longer receive spurious `ValueError` rejections.
- **Malformed reservation data silently dropped**: `build_reservation_entry` now logs a warning when reservation hex data contains unexpected trailing bytes.
- **Unknown `PeriodicRequestType` silently ignored**: Handler now logs an error and breaks instead of silently doing nothing.
- **Memory leak in device info cache**: `get_all_cached()` now evicts expired entries from the cache dictionary instead of only filtering them from the return value.

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v8.1.0

### v7.3.4 (2026-01-27)

#### Fixed
- **Delta temperature calculations**: Normalized deltas to use consistent units and device sensor
  offsets, preventing overstated temperature differences

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v7.3.4

### v7.2.3 (2026-01-16)

#### Fixed
- **Network Errors Triggering False Reauth**: Fixed issue where network errors during authentication startup were incorrectly triggering reauth prompts
  - Root cause: Network errors and invalid credentials were both raised as `AuthenticationError`, making them indistinguishable
  - Solution: Network errors in `sign_in()` and `refresh_token()` now set `retriable=True` flag
  - Impact: Integration can now distinguish transient network failures from actual credential failures
  - Home Assistant will retry automatically without prompting for reauthentication when network is unavailable

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v7.2.3

### v7.2.2 (2025-12-26)

#### Fixed
- **TOU Status Always Showing False**: Fixed `touStatus` field always reporting `False` regardless of actual device state
  - Root cause: Version 7.2.1 incorrectly changed `touStatus` to use device-specific 1/2 encoding, but the device uses standard 0/1 encoding
  - Solution: Use Python's built-in `bool()` for `touStatus` field (handles 0=False, 1=True naturally)
  - Device encoding: 0=OFF/disabled, 1=ON/enabled (standard Python truthiness)

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v7.2.2

### v7.2.0 (2025-12-23)

#### Breaking Changes
- **Class Renames**: `DeviceCapabilityChecker` → `MqttDeviceCapabilityChecker`, `DeviceInfoCache` → `MqttDeviceInfoCache`
  - These classes are MQTT-specific implementations
  - **No impact on this integration** - we don't use these classes directly

#### Added
- **VolumeCode Enum**: Tank capacity identification with human-readable text
  - `VOLUME_50GAL = 65`, `VOLUME_65GAL = 66`, `VOLUME_80GAL = 67`
  - `VOLUME_CODE_TEXT` dict provides display text (e.g., "50 gallons")
  - Used in `DeviceFeature.volume_code` field
- **Temperature Conversion Classes**: Type-safe temperature handling (`HalfCelsius`, `DeciCelsius`)
- **Protocol Converters Module**: Centralized device protocol conversion logic
- **Recirculation Fields**: Additional recirculation system sensors
  - `recirc_model_type_code`: Identifies installed recirculation hardware
  - `recirc_sw_version`: Recirculation controller firmware version
  - `recirc_temperature_min` / `recirc_temperature_max`: Temperature limits
- **Factory Function**: New `create_navien_clients()` for streamlined initialization

#### Changed
- **MQTT Module Reorganization**: Consolidated into cohesive `mqtt` package
- **CLI Framework**: Migrated from argparse to Click framework
- **Examples Reorganization**: Structured into beginner/intermediate/advanced categories

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v7.2.0

### v7.1.0 (2025-12-22)

#### Added
- **Device Capability System**: New device capability detection and validation framework
  - `DeviceCapabilityChecker`: Validates device feature support based on device models
  - `DeviceInfoCache`: Efficient caching of device information with configurable update intervals
  - `@requires_capability` decorator: Automatic capability validation for MQTT commands
  - `DeviceCapabilityError`: New exception for unsupported device features
- **Advanced Control Commands**: New MQTT commands for advanced device features
  - Demand response participation control
  - Air filter maintenance tracking reset
  - Vacation mode duration configuration
  - Water program reservation management
  - Recirculation pump control and scheduling
- **CLI Documentation Updates**: Comprehensive documentation updates for subcommand-based CLI
- **Model Field Factory Pattern**: New field factory to reduce boilerplate in model definitions

#### Changed
- **CLI Output**: Numeric values in status output now rounded to one decimal place for better readability
- `MqttDeviceController` now integrates device capability checking with auto-caching of device info
- **MQTT Control Refactoring**: Centralized device control via `.control` namespace
- **Logging Security**: Enhanced sensitive data redaction (MAC addresses consistently redacted)

#### Fixed
- Type annotation consistency: Optional parameters now properly annotated
- Multiple type annotation issues for CI compatibility
- Mixing valve field: Corrected alias field name
- Vacation days validation: Enforced maximum value validation
- CI linting: Fixed line length violations and import sorting issues
- Parser regressions: Fixed data parsing issues introduced in MQTT refactoring

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v7.1.0

### v7.0.1 (2025-12-18)

#### Fixed
- Minor bug fixes and improvements
- Fixed DREvent enum integration for DR Event Status sensor

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v7.0.1

### v7.0.0 (2025-12-18)

#### Key Changes
- **Python 3.13 minimum**: Library now requires Python 3.13+
- **Comprehensive enumerations module**: New type-safe enums for device control and status
  - `DhwOperationSetting`, `CurrentOperationMode`, `TemperatureType`, `CommandCode`, `ErrorCode`, etc.
  - Enums automatically serialize to human-readable names
- **Python 3.13 features**: PEP 695 type syntax, native `datetime.UTC`, native union syntax

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v7.0.0

### v6.1.1 (2025-12-08)

#### Added
- `MqttDiagnosticsCollector` class for detailed MQTT diagnostics
  - Track connection drops with error information
  - Record connection recovery events
  - Export diagnostic data as JSON for analysis
  - Helps diagnose and troubleshoot MQTT connection issues

#### Features
- Captures connection interruption events with error details
- Records connection success events with return codes and session state
- Provides JSON export functionality for offline analysis
- Designed for Home Assistant integration diagnostics

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.1.1

### v6.1.0 (2025-12-03)

**BREAKING CHANGES**: Temperature API simplified with Fahrenheit input

#### Changed
- `build_reservation_entry()` now accepts `temperature_f` (Fahrenheit) instead of raw `param` value
- `set_dhw_temperature()` now accepts Fahrenheit directly instead of raw integer
- Temperature conversion to half-degrees Celsius handled automatically by the library

#### Removed
- `set_dhw_temperature_display()` removed (was using incorrect conversion formula)

#### Added
- `fahrenheit_to_half_celsius()` utility function for advanced use cases

#### Fixed
- Temperature encoding bug in `set_dhw_temperature()` - was using incorrect "subtract 20" formula

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.1.0

### v6.0.8 (2025-12-02)

#### Changed
- Maintenance release, version bump for PyPI

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.0.8

### v6.0.7 (2025-11-30)

#### Features
- Added TOU (Time-of-Use) override support:
  - New binary sensor entity for TOU override status
  - New switch entity to control TOU override

#### Changed
- Updated nwp500-python dependency to 6.0.7

#### Fixed
- Minor bug fixes and improvements

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.0.7

### v6.0.6 (2025-11-24)

#### Bug Fixes
- Updated nwp500-python dependency to 6.0.6
- Minor bug fixes and improvements

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.0.6

### v6.0.5 (2025-11-21)

#### Bug Fixes
- Updated nwp500-python dependency to 6.0.5
- Minor bug fixes and improvements

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.0.5

### v6.0.4 (2025-11-21)

#### Bug Fixes
- Updated nwp500-python dependency to 6.0.4
- Minor bug fixes and improvements

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.0.4

### v6.0.3 (2025-11-20)

**BREAKING CHANGES**: Migration from custom dataclass-based models to Pydantic BaseModel implementations.

#### Removed
- Removed legacy dataclass implementations for models. All models now inherit from `NavienBaseModel` (Pydantic).
- Removed manual `from_dict` constructors.
- Removed field metadata conversion system.

#### Changed
- Models now use snake_case attribute names consistently; camelCase keys from API/MQTT are mapped automatically via Pydantic.

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.0.3

### v6.0.2 (2025-11-15)

#### Bug Fixes
- Fixed issue with MQTT connection stability

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.0.2

### v6.0.1 (2025-11-08)

#### Bug Fixes
- Fixed `DatetimeFormatError` when parsing device timestamps with fractional seconds
- Improved datetime parsing robustness

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.0.1

### v6.0.0 (2025-11-02)

**BREAKING CHANGES** - However, this integration was already compatible and required no code changes.

#### What Changed in the Library
- **Constructor Callbacks Removed**: `on_connection_interrupted` and `on_connection_resumed` constructor parameters removed from `NavienMqttClient`
  - Migration: Use event emitter pattern instead: `mqtt_client.on("connection_interrupted", handler)`
- **Exception Import Changes**: Backward compatibility re-exports removed from `api_client` and `auth` modules
  - Migration: Import exceptions from `nwp500.exceptions` or package root

#### Migration Status for this Integration
- Already using event emitter pattern (not constructor callbacks)
- All exception imports use correct module (`nwp500.exceptions`)
- No code changes required for v6.0.0 compatibility
- Full compatibility with new architecture

#### Benefits
- Multiple event listeners per event (not limited to one callback)
- Consistent API across all events
- Dynamic listener management (add/remove at runtime)
- Async handler support
- Cleaner architecture and imports

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v6.0.0

### v5.0.2 (2025)

#### Improvements
- **Bug Fix**: Fixed `InvalidStateError` when cancelling MQTT futures during disconnect
  - Prevents race condition when MQTT connection is being torn down
  - Improves stability during reconnection scenarios
  - Better handling of connection state transitions

**Full release notes**: https://github.com/eman/nwp500-python/releases/tag/v5.0.2

### v5.0.0 (2025)

**BREAKING CHANGES** - This integration was updated to handle all changes.

#### What Changed in the Library
- **Exception Handling**: Library now uses specific exception types (`MqttNotConnectedError`, `MqttConnectionError`, `RangeValidationError`, etc.) instead of generic `RuntimeError` and `ValueError`
- **Python Version**: Minimum Python version is now 3.9 (was 3.8)
- **Type Hints**: Migrated to native type hints (PEP 585): `dict[str, Any]` instead of `Dict[str, Any]`

#### Migration Status for this Integration
- All exception handling updated to use new specific exception types
- Integration already uses Python 3.9+ minimum (via Home Assistant requirements)
- Type hints already use PEP 585 native syntax
- All imports and error handling patterns updated
- Full compatibility with new exception architecture

#### Improvements
- **Enterprise Exception Architecture**: Complete exception hierarchy for better error handling
  - Added `Nwp500Error` as base exception for all library errors
  - MQTT-specific exceptions: `MqttError`, `MqttConnectionError`, `MqttNotConnectedError`, `MqttPublishError`, `MqttSubscriptionError`, `MqttCredentialsError`
  - Validation exceptions: `ValidationError`, `ParameterValidationError`, `RangeValidationError`
  - Device exceptions: `DeviceError`, `DeviceNotFoundError`, `DeviceOfflineError`, `DeviceOperationError`
  - All exceptions include `error_code`, `details`, and `retriable` attributes

- **Exception Handling Improvements**:
  - All exception wrapping now uses exception chaining (`raise ... from e`) to preserve stack traces
  - Replaced 19+ instances of generic exceptions with specific types
  - Better error messages and user guidance
  - Structured logging support with `to_dict()` method on all exceptions

- **Critical Bug Fixes**:
  - Fixed thread-safe reconnection task creation from MQTT callbacks (prevents `RuntimeError: no running event loop`)
  - Fixed thread-safe event emission from MQTT callbacks
  - Fixed device control command codes (power-off/on now use correct command codes)
  - Fixed MQTT topic pattern matching with wildcards
  - Fixed missing `OperationMode.STANDBY` enum value
  - Robust enum conversion with fallbacks for unknown values

- **Code Quality**:
  - Modern Python type hints (PEP 585)
  - Better debugging capabilities
  - Cleaner, more maintainable codebase
  - Comprehensive test suite for exceptions

### v4.8.0 (2025)

#### Improvements
- **Token Persistence**: Added `stored_tokens` parameter to `NavienAuthClient.__init__()` for restoring previously saved tokens
- **Session Continuity**: Reduces API load and improves startup time by reusing valid authentication tokens across application restarts
- **Smart Authentication**: Automatically skips authentication when valid stored tokens are provided
- **Auto-Refresh**: Automatically refreshes expired JWT tokens or re-authenticates if AWS credentials expired
- **Rate Limit Prevention**: Avoids hitting API rate limits from frequent restarts

### v4.7.1 (2025)

#### Improvements
- **Bug Fixes**: Minor improvements and bug fixes from v4.7

### v4.7 (2025)

#### Improvements
- **Two-Tier MQTT Reconnection Strategy**: 
  - Quick reconnection (attempts 1-9) for fast recovery from transient network issues
  - Deep reconnection (every 10th attempt) with full credential refresh and subscription recovery
  - Unlimited retries - never gives up permanently
- **Enhanced Error Handling**: Replaced 25 catch-all exception handlers with specific exception types
- **New Public API**:
  - `NavienAuthClient.has_stored_credentials` property
  - `NavienAuthClient.re_authenticate()` method
  - `MqttSubscriptionManager.resubscribe_all()` method
- **Production-Ready MQTT Reconnection**: Never loses connection permanently, handles expired AWS credentials gracefully
- **Code Quality**: Improved error messages, better debugging capabilities, cleaner maintainable codebase

### v3.1.4 (2025)

#### Improvements
- **MQTT Reconnection**: Fixed MQTT reconnection failures due to expired AWS credentials
- **Connection Recovery**: Improved automatic recovery from connection interruptions

### v3.1.3 (2025)

#### Improvements
- **MQTT Reliability**: Improved MQTT reconnection reliability with active reconnection
- **Connection Stability**: Better handling of connection interruptions and recovery

### v3.1.2 (2025)

#### Improvements
- **Authentication**: Fixes 401 authentication errors with automatic token refresh
- **Reliability**: Improved session management and token handling

### v3.1.1 (2025)

#### Improvements
- **Documentation**: PEP 257 compliant docstrings for better IDE support
- **Code Quality**: 80 character line limit for improved readability
- **Comprehensive Documentation**: Enhanced API documentation

### v3.0.0 (2025)

**BREAKING CHANGES**

#### What Changed
- **Removed**: Deprecated `OperationMode` enum (fully replaced by `DhwOperationSetting` and `CurrentOperationMode`)
- **Removed**: Migration helper functions from v2.x
- **Clean API**: Streamlined enum structure for better type safety

#### Enhanced Type Safety
- **DhwOperationSetting**: User-configured mode preferences (Heat Pump, Electric, Energy Saver, High Demand, Vacation, Power Off)
- **CurrentOperationMode**: Real-time operational states (Standby, Heat Pump Mode, Hybrid Efficiency Mode, Hybrid Boost Mode)
- **Better IDE Support**: More specific enum types prevent accidental misuse

## [0.1.0] - 2025-10-23

### Added
- Initial release of Navien NWP500 Heat Pump Water Heater integration
- Support for water heater platform with operation mode control
- 40+ sensor entities for monitoring temperature, power, status, and diagnostics
- 15+ binary sensor entities for boolean status indicators
- Switch entities for power control
- Number entities for temperature setpoint control
- Real-time updates via MQTT connection
- Cloud authentication and device discovery
- Support for operation modes: Energy Saver, Heat Pump, High Demand, Electric
- Configuration flow for easy UI-based setup
- Device-based integration with proper device registry support
- Integration with nwp500-python library v3.1.2

[Unreleased]: https://github.com/eman/ha_nwp500/compare/v0.24.0...HEAD
[0.24.0]: https://github.com/eman/ha_nwp500/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/eman/ha_nwp500/compare/v0.22.2...v0.23.0
[0.22.2]: https://github.com/eman/ha_nwp500/compare/v0.22.1...v0.22.2
[0.22.1]: https://github.com/eman/ha_nwp500/compare/v0.22.0...v0.22.1
[0.22.0]: https://github.com/eman/ha_nwp500/compare/v0.21.1...v0.22.0
[0.21.1]: https://github.com/eman/ha_nwp500/compare/v0.21.0...v0.21.1
[0.21.0]: https://github.com/eman/ha_nwp500/compare/v0.20.1...v0.21.0
[0.20.1]: https://github.com/eman/ha_nwp500/compare/v0.20.0...v0.20.1
[0.20.0]: https://github.com/eman/ha_nwp500/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/eman/ha_nwp500/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/eman/ha_nwp500/compare/v0.17.1...v0.18.0
[0.17.1]: https://github.com/eman/ha_nwp500/compare/v0.17.0...v0.17.1
[0.17.0]: https://github.com/eman/ha_nwp500/compare/v0.16.2...v0.17.0
[0.16.2]: https://github.com/eman/ha_nwp500/compare/v0.16.1...v0.16.2
[0.16.1]: https://github.com/eman/ha_nwp500/compare/v0.16.0...v0.16.1
[0.16.0]: https://github.com/eman/ha_nwp500/compare/v0.15.5...v0.16.0
[0.15.5]: https://github.com/eman/ha_nwp500/compare/v0.15.4...v0.15.5
[0.15.4]: https://github.com/eman/ha_nwp500/compare/v0.15.3...v0.15.4
[0.15.2]: https://github.com/eman/ha_nwp500/compare/v0.15.1...v0.15.2
[0.15.1]: https://github.com/eman/ha_nwp500/compare/v0.15.0...v0.15.1
[0.15.0]: https://github.com/eman/ha_nwp500/compare/v0.14.5...v0.15.0
[0.14.4]: https://github.com/eman/ha_nwp500/compare/v0.14.3...v0.14.4
[0.14.3]: https://github.com/eman/ha_nwp500/compare/v0.14.2...v0.14.3
[0.14.2]: https://github.com/eman/ha_nwp500/compare/v0.14.0...v0.14.2
[0.14.0]: https://github.com/eman/ha_nwp500/compare/v0.3.0...v0.14.0
[0.1.5]: https://github.com/eman/ha_nwp500/compare/v0.1.4...v0.1.5
[0.1.4]: https://github.com/eman/ha_nwp500/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/eman/ha_nwp500/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/eman/ha_nwp500/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/eman/ha_nwp500/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/eman/ha_nwp500/releases/tag/v0.1.0
