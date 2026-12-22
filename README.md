# Solis Modbus Emulator for Home Assistant

A custom integration that makes Home Assistant answer Modbus TCP as a **virtual
Solis S6 hybrid inverter**. Written to let a Tibber Bridge control an AlphaESS
VitaPower (via [alphaess_modbus_vitapower](https://github.com/onsmam/HA-Alphaess-vitapower)),
but every source is a Home Assistant entity of your choice.

The emulator:

1. answers Tibber's reads with **real measurements** from Home Assistant entities;
2. stores Tibber's Remote Dispatch writes (44100–44199) and exposes them as
   **entities**;
3. **sends nothing to the battery.** Your automation decides whether the battery
   follows Tibber (see [Automation](#automation)).

It reports the nominal power (default 3680 W) as the maximum charge and discharge
power everywhere, or less when the BMS limits it.

```text
Tibber Bridge ──TCP 502──► solis_emulator (this integration)
                              │ reads  ◄── Home Assistant entities (event driven)
                              │ writes ──► emulator entities (Tibber's command)
                              ▼
Automation: Grid Rewards active for the battery? ─ yes → battery follows "Tibber power effective"
                                                  └ no  → your own control (e.g. DAO)
```

Requires Home Assistant **2026.10 or newer**.

## Installation (HACS)

1. HACS → ⋮ → Custom repositories → `https://github.com/onsmam/ha-solis-emulator`,
   type *Integration*.
2. Install *Solis Modbus Emulator* and restart Home Assistant.
3. Settings → Devices & services → Add integration → *Solis Modbus Emulator*.

### Port 502

Tibber connects on port 502. If something else on the Home Assistant host already
listens there (for example the `ha-modbusproxy` add-on), either:

- move that to another port (e.g. `listenport: 503`) and let the emulator take 502, or
- run the emulator on another port (e.g. 1502) and forward 502 to it.

Whether Home Assistant Core may bind port 502 on your installation is not verified.
If the port is taken or cannot be bound, the entry retries and the log says why.

## Configuration

Everything can be changed later under *Configure*.

**Step 1 – network and identity**

| Setting | Default | |
|---|---|---|
| Listen port | 502 | |
| Allowed writers | `192.168.1.161` | Other addresses get exception 0x01 on writes, and are counted. |
| Allowed readers | empty = everyone | Writers may always read. |
| Unit IDs | empty = every unit ID | Requests for other unit IDs get no answer. |
| Model code (35000) | `0x2090` | Presets `0x2090`, `0x2091`, `0x2030`, `2030`; any 16-bit value can be typed. |
| Model string (FC17/FC43) | `Solis S6-EH1P` | |
| Serial number | `S2WLSTEMU000001` | Synthetic. |
| Nominal power | 3680 W | |
| Nominal battery voltage | 38.4 V | For the Ah value in 43019. |
| Stale timeout | 30 s | |
| Signed battery power | on | 33149-33150: on = + charge / − discharge (as the Victron flow), off = absolute with the direction in 33135. |
| Remote Dispatch version (34503) | 1 | |

**Step 2 – sources.** One section per source: entity, factor, invert. The value used
is `state × factor`, negated when *invert* is on. The emulator's conventions:

| Source | Unit | Sign |
|---|---|---|
| Grid power | W | + import / − export (a kW sensor needs factor 1000) |
| PV power | W | ≥ 0 |
| Battery power (DC) | W | + discharge / − charge, at the battery: 33149–33150 and 33135 |
| Battery power AC side | W | + discharge / − charge, at the AC side: house load (33147). Empty: battery power is used |
| SOC, SOH, charge/discharge SOC limit | % | |
| Battery voltage / current / temperature | V / A / °C | |
| Capacity | kWh | |
| BMS max charge / discharge power | W | |

Sources may be left empty; their registers read 0.

**Stale sources.** A source that is `unavailable`/`unknown` keeps its last value
until the stale timeout. After that 25003 bit 0 (ready) clears; a stale battery
power reads 0; the other registers keep their last value.

## Register map

Decimal addresses; FC3 and FC4 return the same values; 32-bit values high word
first; unknown registers read 0. Page numbers refer to Solis' *RS485_MODBUS
ESINV-33000ID Hybrid Inverter* document.

| Register | Type | Content |
|---|---|---|
| 33000–33021, 33069 | | Identity, synthetic serial, firmware (values from victron-solis-modbus) |
| 33043 | S16, 0.1 °C | Battery temperature |
| 33057–33058 | U32, W | PV power |
| 33067 | U16, 10 VA | Nominal power / 10 |
| 33121 | U16 | Operating status bits (Appendix 4): BIT00 normal operation = 1 while the sources are fresh, else 0 |
| 33133 | U16, 0.1 V | Battery voltage |
| 33134 | U16, 0.1 A | Battery current, absolute |
| 33135 | U16 | 1 = discharging (above 0 W), else 0 |
| 33139 / 33140 | U16, % | SOC / SOH |
| 33141 | U16, 0.01 V | Battery voltage (as the Victron flow; not in the Solis document) |
| 33146–33147 | U16 in 33147 | House load (grid + PV + AC battery discharge, ≥ 0); 33146 = 0, so a U32 read gives the same number |
| 33148 | S16 | Backup load: 0 |
| 33149–33150 | S32, W | Battery power at the battery, DC: + charge / − discharge (or absolute: see settings) |
| 33151–33152 | S32, W | AC grid port: 0, as the Victron flow |
| 33263–33264 | S32, W | Grid power, + export / − import |
| 34502 / 34503 | U16 | Remote Dispatch valid (0xAA55) / version |
| 34504 | U16 | Running status as the Victron flow: 2 while 44100 = 1, else 0 |
| 34617–34626 | S32 | Other ports (p. 36): 0, as the Victron flow |
| 35000 | U16 | Model code |
| 43010 / 43011 | U16, % | Max charge SOC / over-discharge SOC |
| 43018 | U16, % | Forced-charge SOC: max(4, 43011 − 5) |
| 43019 | U16, Ah | Capacity kWh × 1000 / nominal battery voltage |
| 43483–43488 | U16 | Energy storage functions (p. 67): 0, as the Victron flow |
| 25002 | U16 | 0xAA55 |
| 25003 | bits | bit 0 sources fresh, bit 1 BMS below nominal |
| 25004–25007 | U32, W | Available charge / discharge power: min(nominal, BMS) |
| 25008–25011 | U32, W | AC port import / export: nominal |
| 44100–44199 | | Remote Dispatch (writable, below) |

Writes to the read registers are acknowledged and ignored.

### Remote Dispatch (44100–44199)

Stored as written and read back as written, as the Victron flow does; back to
defaults after a restart. Defaults as the flow: 44101 = 5, 44105 = 1, the rest 0.
While 44100 = 1, 44101 reads the remaining minutes. An out-of-range value is stored,
logged as a warning, and not used for the effective power:

| Register | Used when |
|---|---|
| 44100 enable | 1 |
| 44101 failsafe | 1–1440 min, else 5 min |
| 44105 mode | 1–6 |
| 44106–44107 power (S32, 10 W, + charge) | always; clamped to ± min(nominal, BMS) |
| 44108 flags | per 2-bit field: 1 or 2 is taken, 0 or 3 keeps the previous value |
| 44109 / 44110 SOC window | lower < upper ≤ 100, else no window |
| 44111 reserve SOC / 44112 PV limit | shown only |
| 44116–44199 schedules | stored and logged only |

**Dispatch active** = 44100 is 1 and the last write to 44100–44115 is younger than
the failsafe interval.

**Tibber power effective** (what the battery should do, + charge / − discharge):

- not active → unavailable;
- mode 1 → 0 W;
- mode 2 → the requested power, limited to ± min(nominal, BMS limit); with grid
  charging forbidden (44108 bits 4-5 = 2) charging is limited to the PV surplus;
  discharging blocked (bits 10-11 = 2) → no discharge; no charging at SOC ≥ the window's upper limit;
  no discharging at SOC ≤ max(the window's lower limit, discharge SOC limit);
- modes 3–6 → unknown, attribute `status: niet_ondersteund`.

### Checking what Tibber reads

`scripts/tibber_read.py` reads the same blocks as the Tibber Bridge (FC4 and FC3
44100-44116, unit 1), plus the identity and 43483-43488, and prints them decoded.
Read only. Needs pymodbus 3.13:

```bash
pip install "pymodbus==3.13.1"
python scripts/tibber_read.py 192.168.1.80 --loop 10
```

## Entities

Device *Solis Emulator*; the entity IDs are fixed, whatever the language.

| Entity | |
|---|---|
| `select.solis_emulator_besturing` | Who controls the battery: `dao`, `tibber` or `auto` (Tibber during Grid Rewards). Kept across restarts. Only for your automations: the emulator does not act on it, and Tibber's writes are accepted whatever is chosen |
| `binary_sensor.solis_emulator_dispatch_actief` | Dispatch active |
| `sensor.solis_emulator_tibber_modus` | standby / batterij / pcc / ac_poort / eigen_verbruik / teruglevering / onbekend |
| `sensor.solis_emulator_tibber_vermogen_gevraagd` | Raw 44106-07 × 10 W |
| `sensor.solis_emulator_tibber_vermogen_effectief` | **The value to follow**; attributes `status`, `limited_by` |
| `binary_sensor.solis_emulator_netladen_toegestaan` | 44108 bits 4-5 = 1; unknown until Tibber writes the field |
| `binary_sensor.solis_emulator_ontladen_geblokkeerd` | 44108 bits 10-11 = 2; unknown until Tibber writes the field |
| `sensor.solis_emulator_soc_ondergrens` / `_soc_bovengrens` / `_reserve_soc` | 44109 / 44110 / 44111 |
| `sensor.solis_emulator_failsafe_interval` | 44101 |
| `sensor.solis_emulator_laatste_dispatch` | Time of the last valid command |
| `sensor.solis_emulator_gemeld_huisverbruik` | 33147, as reported |
| `sensor.solis_emulator_gemeld_batterijvermogen` | Battery power, Solis sign (+ charge) |
| `binary_sensor.solis_emulator_client_verbonden` | An allowed writer has a connection open |
| `sensor.solis_emulator_geweigerde_schrijfacties` | Refused writes |
| `sensor.solis_emulator_laatste_registerreeks` | Last read range; attributes: the 20 most read ranges, unit IDs seen |

The diagnostics download holds every register and the last 200 requests
(time, IP, unit, function code, address, count, values, status).

## Logging

```yaml
logger:
  logs:
    custom_components.solis_emulator: debug
```

`debug`: every request. `info`: every Remote Dispatch write, decoded; dispatch on/off.
`warning`: refused writes, invalid values, unknown function codes, stale sources,
failsafe expiry.

## Automation

[`examples/dao_tibber_vitapower_automation.yaml`](examples/dao_tibber_vitapower_automation.yaml):
the battery follows Tibber while Grid Rewards is active for the battery, otherwise
Day Ahead Optimizer. Use the battery's own *Grid Reward Active* binary sensor from
[tibber_grid_rewards](https://github.com/JohNan/homeassistant-tibber_grid_rewards),
not the house-wide one, which also switches on for a car.

`sensor.solis_emulator_tibber_vermogen_effectief` can change often; consider a
throttle to limit Modbus writes to the battery.

## Not verified

These depend on Tibber and are not known yet; the request log and the diagnostics
are there to find out:

1. Which model code and string Tibber accepts.
2. Absolute or signed battery power in 33149-33150.
3. Which registers Tibber reads (25xxx, 33121, 33000, …), and which unit ID.
4. Whether Home Assistant Core may bind port 502.
5. Whether Tibber accepts an AlphaESS reporting as a Solis. The measurements are
   always real.

## Development

```bash
python3 -m pip install -r requirements_test.txt -r requirements_lint.txt
python3 -m pytest
python3 -m ruff check . && python3 -m ruff format --check .
```

The Modbus server is written on asyncio (`server.py`) rather than with pymodbus,
so it cannot conflict with the pymodbus version Home Assistant ships; the tests use
pymodbus as a client.

## Credits

Identity, firmware and register values follow
[pieterjanvz/victron-solis-modbus](https://github.com/pieterjanvz/victron-solis-modbus)
(MIT). Not affiliated with Solis/Ginlong, Tibber or AlphaESS.

## Nederlands — snel installeren

1. HACS → ⋮ → Aangepaste repositories → `https://github.com/onsmam/ha-solis-emulator`,
   type *Integratie*; installeren en Home Assistant herstarten.
2. Zorg dat poort 502 vrij is (zie *Port 502*), of kies een andere poort.
3. Integratie toevoegen: *Solis Modbus Emulator*. Stap 1: poort, IP van de Tibber
   Bridge, model. Stap 2: de bronentiteiten; een netsensor in kW krijgt factor 1000.
4. In de Tibber-app het apparaat toevoegen als Solis-hybride op het IP van Home Assistant.
5. Automation: [`examples/dao_tibber_vitapower_automation.yaml`](examples/dao_tibber_vitapower_automation.yaml),
   met de eigen *Grid Reward Active*-sensor van de batterij.
