am# Phone location → weather where you are

The iPhone sends its position to the laptop every couple of hours, and whenever you leave or get home.
The server saves each position with the weather at that place and hour (temperature, humidity, UV,
from Open-Meteo). The routine then uses it:

- **"Outside"** on the Today screen is the weather where your phone is, not at home.
- **The evening routine looks back at your day out:**
  - A day in cold (below 8 °C) or dry (below 45 % RH) air picks a richer moisturiser.
  - Strong sun (UV 6 or more) postpones exfoliating acids and retinoids by a night.

Away from home the phone can't reach the laptop on your Wi-Fi. **Tailscale** (free) puts both devices on
a private, encrypted network, so it works from anywhere. Only your own devices can reach it.

Setup takes about 10 minutes.

## 1. Tailscale on the laptop

1. Install it: `winget install Tailscale.Tailscale`, or download it from https://tailscale.com/download/windows.
2. Open Tailscale from the system tray and sign in. A Google or Apple account is fine.
3. In PowerShell, run `tailscale ip -4`. Note the address; it starts with `100.`.

## 2. Tailscale on the iPhone

1. Install **Tailscale** from the App Store and sign in with the **same account**.
2. Turn the VPN on and allow it in the iOS prompt.

   It stays on in the background, and only traffic to your own devices goes through it.
3. Check it works: in Safari, open `http://100.x.y.z:8000/api/locations`, using the address from step 1.3.

   A short error message about the API key means the phone reached the laptop.

## 3. The "Log location" shortcut

Open **Shortcuts**, tap **+**, name it **Log location**, and add these actions in order:

1. **Get Current Location**.
2. **Get Details of Locations**, with the detail set to **Latitude**.
3. **Set Variable**, named `Lat`.
4. **Get Details of Locations**, with the detail set to **Longitude**. Its input is *Current Location*:
   tap the input and choose the Current Location variable.
5. **Set Variable**, named `Lon`.
6. **Get Contents of URL**:
   - URL: `http://100.x.y.z:8000/api/locations`
   - Show more → Method: **POST**
   - Headers: add `X-API-Key`. The value is the key in the laptop's `.api_key` file, the same key the
     phone app uses.
   - Request Body: **JSON**, with these fields:
     | Key | Type | Value |
     |---|---|---|
     | `latitude` | Number | `Lat` |
     | `longitude` | Number | `Lon` |
     | `source` | Text | `shortcuts` |

Tap ▶ to run it once. Allow location access when asked; *While Using the App* is enough. The result
should start with `"message":"Saved: … km from home, … °C …"`.

## 4. Make it run by itself

In Shortcuts, go to **Automation**, then **+**:

- **Time of Day**: 08:00, Daily, **Run Immediately** (turn off *Notify When Run*), and choose the action
  **Log location**.
  Repeat for **10:00, 12:00, 14:00, 16:00, 18:00 and 20:00**. iOS has no "every 2 hours" option.
- **Leave**: choose your home address, Any Time, Run Immediately, Log location. This records when you go out.
- **Arrive**: the same for home. This records when you're back, so the time out is accurate.

## Check it's working

- **On the laptop:** `.venv\Scripts\python.exe scripts\collection_status.py` lists positions per day.
- **On the phone:** after a day out, the Today screen shows a second line, for example
  *"Out today 6 h, up to 16 km · coldest 4 °C · driest 62 % · UV up to 1"*.

## Privacy

- Positions stay in the laptop's database.
- `export_data.py` rounds them to about 1 km before writing `dataset/locations.csv` for the repo.
  Check that file before you publish it.
- The home coordinates used for "km from home" are in `app/places.py`, or `SKINCARE_LAT` and
  `SKINCARE_LON` if set.
