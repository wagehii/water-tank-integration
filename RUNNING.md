The full project description is in [README.md](README.md).

## Demo day: restarting on a machine that has already run it

Use this sequence on the machine that was set up before. Keep each service terminal open while the demo is running.

1. Start Docker Desktop and wait until it is running.
2. In a terminal: `cd broker`, then `docker compose up -d`.
3. New terminal: `cd twin`, then `python twin_service.py`.
4. New terminal: `cd twin`, then `python fake_esp32.py`.
5. New terminal: `node-red`.
6. Open `http://localhost:1880/ui`.

The one-time setup never needs repeating: `pip install`, `npm install node-red-dashboard`, importing `nodered/flows.json`, and setting the broker config node to `localhost:1883`.

For the Wokwi device, the ready-made simulation project with the corrected sketch and diagram already loaded is here: https://wokwi.com/projects/482648475792662529

## Running with no internet

The broker, the twin and the dashboard run locally and need no internet. Only Wokwi needs internet. Without internet, run `python fake_esp32.py` as the device and everything except the Wokwi sketch works.

To stop the bridge from logging connection errors while offline, comment out the `connection test-mosquitto` block in `broker/mosquitto.conf`, then run `docker compose up -d --force-recreate` from the `broker` folder.

To use Wokwi again when internet is available, uncomment the `connection test-mosquitto` block and recreate the container with `docker compose up -d --force-recreate` from the `broker` folder. A phone hotspot is enough to run the Wokwi sketch.

## First time on a fresh machine (cloning this repo)

Install Python 3.10 or newer, Docker Desktop, and Node.js 20 or newer. Install Node-RED and node-red-dashboard:

```bat
npm install -g --unsafe-perm node-red
cd %USERPROFILE%\.node-red
npm install node-red-dashboard
```

From the repository folder, install the Python packages:

```bat
pip install -r twin/requirements.txt
pip install -r broker/requirements.txt
```

Start the broker with `docker compose up -d` in the `broker` folder. Start Node-RED, import `nodered/flows.json`, set the broker config node to `localhost` port `1883`, and deploy. Then follow the six steps in the demo-day section above. These are the steps teammates should follow when they first clone the repo.
