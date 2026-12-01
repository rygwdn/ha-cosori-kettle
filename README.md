# Home Assistant Cosori Kettle BLE Integration

Control your Cosori smart kettle from Home Assistant via Bluetooth Low Energy (direct BLE connection).

## Features

- **Real-time monitoring**: Temperature, setpoint, on-base status, heating state
- **Remote control**: Start/stop heating, adjust target temperature (40-100°C / 104-212°F)
- **Climate entity**: Native thermostat card with preset modes (Boil, Green Tea, Oolong, Coffee, MyBrew)
- **Automation-ready**: Schedule heating with Home Assistant automations and control hold timers
- **Remembered heating settings**: Generic turn-on resumes the last valid observed preset and temperature
- **Additional controls**: Writable MyBrew temperature, Maintain Hold Temp, Kettle Sounds, and persistent Always Hold settings
- **Automatic protocol detection**: V0 and V1 firmware handling; new V1 settings require recognized status fields

## Credits

Built on top of the original [ESPHome implementation](https://github.com/barrymichels/CosoriKettleBLE) by @barrymichels

## Hardware Compatibility

- [**Cosori Electric Gooseneck Kettle** with BLE](https://www.amazon.com/COSORI-Electric-Gooseneck-Variable-Stainless/dp/B08BFS92RP)
- **Model:** CS108-NK
- **Hardware tested for the additional controls:** 1.0.00, firmware R0007V0012 (V1). Older V0 hardware has not been retested.

**Specifications:**
- Temperature range: 40-100°C (104-212°F)
- Native delayed start: advertised up to 12 hours; not exposed by this Home Assistant integration and not independently verified in this update
- Hold time: advertised up to 60 minutes; the existing session control exposes a wider range that has not been fully verified

**IMPORTANT:** The kettle only supports ONE BLE connection at a time. Disconnect from the official app or other devices before connecting.

---

# Home Assistant Integration

## Installation

### HACS (Recommended)

1. Open HACS in Home Assistant
2. Go to "Integrations"
3. Click the three dots menu in the top right
4. Select "Custom repositories"
5. Add this repository URL: `https://github.com/rygwdn/ha-cosori-kettle`
6. Select category "Integration"
7. Click "Add"
8. Find "Cosori Kettle BLE" in HACS and click "Download"
9. Restart Home Assistant
10. Go to Settings > Devices & Services > Add Integration
11. Search for "Cosori Kettle BLE"

### Manual Installation

1. Copy `custom_components/cosori_kettle_ble` to your Home Assistant `custom_components` folder
2. Restart Home Assistant
3. Go to Settings > Devices & Services > Add Integration
4. Search for "Cosori Kettle BLE"

## Configuration

The integration supports automatic Bluetooth discovery. Your kettle must be:
- Powered on and on its base
- Within Bluetooth range
- **NOT connected to another device** (disconnect from official app first)

### First-Time Pairing

To pair your kettle for the first time:
1. **Press and hold the "MyBrew" button** on the kettle until it enters pairing mode
2. The kettle will be discoverable via Bluetooth
3. Follow the Home Assistant configuration flow to complete pairing

### Capturing Registration Key from Mobile App

<details>
<summary>Expand for details</summary>

If you've already paired your kettle with the official Cosori mobile app and you would like to be able to continue using the app, you can extract the registration key by capturing Bluetooth traffic. You will need to disable the Home Assistant integration whenever you want to use the mobile app as the kettle only supports a single connection.

#### iOS/macOS
Use PacketLogger via Apple's Bluetooth debugging profile:
- Follow the guide at: https://www.bluetooth.com/blog/a-new-way-to-debug-iosbluetooth-applications/
- Open the Cosori app and connect to your kettle
- Look for three consecutive packets sent to the kettle

#### Android
Use Android's built-in Bluetooth HCI snoop log:
- Guide: https://sps-support.honeywell.com/s/article/How-to-capture-Bluetooth-traffic-from-and-to-an-Android-Device
- Enable Bluetooth HCI snoop log in Developer Options
- Open the Cosori app and connect to your kettle
- Retrieve the btsnoop_hci.log file

#### Extracting the Registration Key

When you open the app, it sends three consecutive packets to the kettle. Look for:
1. **First packet** (exactly 20 bytes): `a5 XX:XX:XX:XX:XX 0181d100 YY:YY:YY:YY:YY:YY:YY:YY:YY:YY`
2. **Second packet** (exactly 20 bytes): Full payload is needed
3. **Third packet** (exactly 2 bytes): Final bytes needed

The registration key is formed by:
- Taking the last 10 bytes from the first packet (after the `0181d100` command bytes)
- Concatenating with all 20 bytes from the second packet
- Concatenating with all 2 bytes from the third packet
- These 32 bytes are ASCII-encoded hex characters representing the 16-byte registration key

The Home Assistant config flow includes a helper to parse these packets automatically. Simply paste the three raw packets into the config UI.

</details>

---

# Climate Entity & Thermostat Card

The integration automatically creates a climate entity in Home Assistant, allowing you to use the native thermostat card with its semi-circle temperature slider.

### Provided Entities

- **Climate entity** - Off/Heat mode with temperature control and preset modes
- **Sensors** - Temperature, Setpoint, On Base status, Heating status, MyBrew setting
- **Switches** - Baby Formula Mode, Maintain Hold Temp, Kettle Sounds, Always Hold Temp
- **Numbers** - MyBrew Temperature, Session Keep Warm Duration, Always Hold Duration
- **Hold time sensors** - Remaining seconds and a formatted minutes:seconds display

The new V1 settings are unavailable if their status fields cannot be recognized. Always Hold Duration is available when Always Hold is enabled. Session Keep Warm Duration affects the current session; Always Hold Duration is the persistent default for future cycles (5–60 minutes). See the [integration README](custom_components/cosori_kettle_ble/README.md#kettle-controls-and-hold-timing) for details.

### Detailed Kettle Controls

For explanations of each kettle setting, including Baby Formula Mode,
Maintain Hold Temp, Always Hold Temp, MyBrew, and the differences
between session and persistent hold durations, see the
[Detailed Kettle Controls Guide](custom_components/cosori_kettle_ble/README.md).

### Using the Thermostat Card

The thermostat card provides:
- **Semi-circle temperature slider** (40-100°C / 104-212°F)
- **Current temperature** display
- **Mode control** (OFF / HEAT)
- **Preset modes** (Boil, Green Tea, Oolong, Coffee, MyBrew)
- **Action indicator** (IDLE / HEATING)

### How It Works

- **OFF mode**: Kettle is idle, not heating
- **HEAT mode**: Generic turn-on resumes the last valid observed heating setting, or Boil (100°C / 212°F) if none is known. It does not restart an already active heating or hold cycle. Restarting or reconnecting Home Assistant does not start heating.
- **Preset modes**:
  - Boil: 212°F (100°C)
  - Green Tea: 180°F (82°C)
  - Oolong: 195°F (91°C)
  - Coffee: 205°F (96°C)
  - MyBrew: Custom temperature (configurable)
- **Temperature slider**: Adjust custom temperature (40-100°C / 104-212°F)
- **Current temperature**: Shows actual water temperature
- **Action**: Shows HEATING when actively warming, IDLE otherwise

**Note:** Home Assistant displays temperatures in your preferred unit (Celsius or Fahrenheit). The kettle natively uses Fahrenheit, and all conversions are handled automatically.

---

# Protocol Information

This component implements the Cosori kettle BLE protocol. The protocol version (V0/V1) is automatically detected from the kettle's firmware version.

See [PROTOCOL.md](PROTOCOL.md) for complete details.

---

# Troubleshooting

## Kettle Not Connecting / Not Found

1. **Check for active connections**: The kettle only supports ONE BLE connection at a time. Disconnect from the official app or any other integration first
2. **Check logs**: Enable debug logging
3. **Restart**: Power cycle the kettle and/or restart Home Assistant

## Kettle Shows "Unavailable"

- Check Bluetooth adapter status in Home Assistant
- Verify Bluetooth adapter is online
- Restart Home Assistant

## Commands Not Working

- Ensure kettle is on base (`binary_sensor.kettle_on_base` should be ON)
- Check connection status
- Enable debug logging to see protocol packets

## Temperature Doesn't Reach Exact Setpoint

The kettle may report temperatures 1-3°F below the setpoint when holding temperature. This is normal behavior:

- The kettle cycles heating to maintain temperature
- Temperature readings may fluctuate between 209-212°F when set to 212°F
- Use a threshold automation (e.g., `above: 205`) instead of exact temperature matching

## Using Official Mobile App

To use the official Cosori mobile app (which requires exclusive BLE access):

1. Disable the integration in Home Assistant
2. Use the official app
3. When done, disconnect from the app
4. Enable the integration in Home Assistant


---

# Development

## Contributing

Contributions welcome! Please open an issue or PR on GitHub.

## Python Library

A standalone Python library is included at `custom_components/cosori_kettle_ble/cosori_kettle/` for controlling the kettle outside of Home Assistant.

## Testing

```bash
# Run all tests
uv run pytest

# Run library tests only
uv run pytest tests/library/ -v

# Run HA component tests only
uv run pytest tests/ha_component/ -v
```

---

## License

MIT License - see LICENSE file for details

## Disclaimer

This is an unofficial third-party component. Use at your own risk. The author is not affiliated with Cosori.
