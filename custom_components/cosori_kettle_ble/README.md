# Cosori Kettle BLE - Home Assistant Integration

Home Assistant custom component for controlling Cosori smart kettles via Bluetooth Low Energy (BLE).

**For complete documentation, installation instructions, and usage examples, see the [main README](../../README.md).**

## Quick Links

- **Installation**: See [Option 2: Home Assistant Integration](../../README.md#option-2-home-assistant-integration) in main README
- **Usage Examples**: See [Usage Examples](../../README.md#usage-examples) in main README
- **Troubleshooting**: See [Troubleshooting](../../README.md#troubleshooting) in main README
- **Protocol Details**: See [PROTOCOL.md](../../PROTOCOL.md)

## Features

- Climate entity with preset modes (Boil, Green Tea, Oolong, Coffee, MyBrew)
- Generic turn-on resumes the last observed valid heating setting
- Writable MyBrew temperature, Maintain Hold Temp, Kettle Sounds and Always Hold controls
- Separate session and persistent hold durations, with numeric and formatted remaining time
- Temperature sensors and control
- On-base detection
- Heating status
- Baby formula mode switch
- Automatic protocol version detection (V0/V1)

## Kettle controls and hold timing

The following additional controls have been tested on the CS108-NK (hardware
1.0.00, firmware R0007V0012, protocol V1). Support on older V0 hardware has not
been established.

Maintain Hold Temp, Kettle Sounds and Always Hold controls are available only
when the integration detects V1 and a valid Boolean field is reported by the
kettle. A reported `false` still counts as a supported setting. These checks
are protocol evidence, not a guarantee of support on all firmware versions.
The integration checks fresh status before writing these settings. Older or
unrecognized devices retain the legacy controls; new settings are unavailable
when their capability cannot be established. Always Hold Duration also requires
Always Hold to be enabled. If Always Hold is not reported, heating retains the
legacy zero-hold default rather than guessing a persistent duration.

| Control | What it does |
| --- | --- |
| Always Hold Temp | Automatically enables temperature holding for subsequent heating cycles. |
| Always Hold Duration | Persistent default hold duration (5–60 minutes). The integration remembers the last valid duration when the setting is disabled. |
| Session Keep Warm Duration (formerly Keep Warm Duration) | Configures the hold duration for the current session, independently of the persistent default. Zero disables session holding. The existing integration exposes 0–240 minutes; the full range has not been verified on hardware. |
| Maintain Hold Temp | Allows the kettle to resume its hold cycle after a brief lift from the base (within 60 seconds on the tested model). |
| Kettle Sounds | Enables or disables the kettle's audible notifications. |
| MyBrew Temperature | Changes the saved custom temperature without starting a heating cycle. |
| Baby Formula Mode | Boils water first, then allows it to cool for formula preparation. |

### Baby Formula Mode

According to [Cosori's CS108-NK product documentation](https://cosori.com/collections/the-smart-cosori-appliances/products/smart-electric-gooseneck-kettle-cs108-nk), this mode heats water to boiling before allowing it to cool for formula preparation, rather than simply heating water directly to a lower temperature.

The switch controls the kettle's built-in mode; it is not a separate Home Assistant heating or cooling automation. The exact cooling target and hold behavior have not been independently verified on the tested firmware. Follow the formula manufacturer's preparation instructions and applicable infant-feeding guidance; this mode alone does not ensure that prepared formula is safe.

### Remembered heating setting

Generic climate turn-on (including selecting Heat without an explicit preset)
resumes the last recognized active heating preset and temperature observed by
Home Assistant, including physical starts when status is received. Preferences
are stored across restarts; if no valid setting is known, turn-on defaults to
Boil (212°F / 100°C). Fixed presets use their defined target temperatures.
Generic turn-on requests fresh status and skips the start if heating or holding
is already active. Explicit preset or temperature selections may change the
active cycle. When idle, the climate target and preset reflect remembered
intent, while the separate target sensor reports device status. Reconnecting
or restarting Home Assistant does not itself start heating.

### Why are there two hold durations?

Always Hold Duration is the default for future heating cycles. Session Keep
Warm Duration is an override for the current session. For example, set Always
Hold to 45 minutes and start heating. The session should initially use 45
minutes. Changing the session to 60 minutes changes that session, not the
stored 45-minute default. A subsequent heating start with Always Hold enabled
should again use the persistent default.

The two controls use separate BLE selectors (F2 selector 01 for Always Hold,
selector 00 for session Keep Warm). They should not be synchronized automatically.

### Remaining hold time

- **Remaining Hold Time** retains its numeric seconds value for automations
  and existing entity references.
- **Remaining Hold Time Display** shows the same reported value as total minutes
  and seconds (for example, `3438` seconds becomes `57:18`). It updates when
  the integration receives updated kettle status; it is not a locally ticking timer.

### Bluetooth reliability

Selected absolute settings (MyBrew temperature, Maintain Hold, sounds, Always
Hold enable and duration) use a bounded retry after an acknowledgement timeout.
The integration first requests fresh device status and retries the write only if
that status confirms the requested setting was not applied. It verifies the
result after the retry and reports failure if it cannot confirm the setting.
Heating and session timer commands are not automatically replayed by this mechanism.

## Important Notes

- **The kettle only supports ONE BLE connection at a time.** Sharing an existing VeSync registration key with Home Assistant was verified on the tested firmware, but the app and integration cannot maintain simultaneous BLE connections.
- Automatic Bluetooth discovery is supported
- All temperatures are in Fahrenheit (converted automatically by Home Assistant)
