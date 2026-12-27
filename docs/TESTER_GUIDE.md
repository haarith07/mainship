# Testing mainship on your cameras

It takes about 30 minutes, and we do it with you online. mainship runs on your computer, so your video stays with you.

## What you need
- **A camera that sees open sky.** A wired or Wi-Fi IP camera, or a recorder. Battery cameras and Ring, Blink or Nest usually don't work.
- **The camera's own user name and password.** Not your account with the maker. For Tapo, make a "camera account" in the Tapo app first.
- **A computer that can stay on for 14 days,** on the same network as the camera, with 8 GB of free space. A Mac with an M-series chip, or a PC with an NVIDIA graphics card, is best.
- **Someone who can fly a small drone there,** legally and with the landowner's permission.

## 1. Install
**Mac**
1. Install Python from python.org (the big yellow button).
2. Download https://github.com/haarith07/mainship/archive/refs/heads/main.zip and open it.
3. Open Terminal, type `cd ` with a space after it, drag the mainship folder onto the window and press Enter.
4. Type `python3 start.py` and press Enter.

**Windows**
1. Install Python from python.org. Tick "Add python.exe to PATH" on the first screen.
2. Download https://github.com/haarith07/mainship/archive/refs/heads/main.zip, right-click it and choose Extract All.
3. Open the extracted folder until you see `start.py`. Click the address bar, type `cmd` and press Enter.
4. Type `py start.py` and press Enter.

The first start downloads what it needs and can take several minutes. Then mainship opens in your browser. Leave the black window open: closing it stops mainship.

That window also says what mainship runs on. If your PC has an NVIDIA card but it says "running on the processor", update the NVIDIA driver, delete the `.run/env` folder inside the mainship folder and start it again.

## 2. Add your camera
1. Click **Add camera**, then **Find cameras on this network**. If yours isn't listed, type its address, such as 192.168.1.20.
2. Enter the camera's user name and password. mainship checks the picture before it saves.
3. Look at the small picture at the bottom. It shows a number of **looks/s** (looks per second). **It should be 1 or more.** Below 1, a drone that is only in view for 10 seconds can be missed: use a faster computer or fewer cameras.

If it won't connect:
- **Wrong user name or password:** make a separate camera account in the maker's app.
- **Nothing found on a Mac:** System Settings > Privacy & Security > Local Network > allow Terminal.
- **Still stuck:** send us the make, the model and the message. Never send the password.

## 3. Keep it running
- Turn off sleep and plug the computer in. Hours when it sleeps don't count.
- After a restart, start it again the same way. Your cameras and alerts are still there.

## 4. Every day: two minutes
Open the console and click **History**. It shows how many alerts need checking. Look at each picture and answer **Was it a drone? Yes / No**. This is the most useful thing you do.

## 5. Fly at least five times
Fly on different days, near and far. For each flight, write down when the drone came into view and when it left, using the clock on the mainship computer. Save it in the mainship folder as `flights.csv`:

    start,end,note
    2027-01-22T14:03:10,2027-01-22T14:05:00,over the yard

## 6. Your report
In the same kind of window as step 1:
- Mac: `python3 tools/trial_report.py --site "Your site" --flights flights.csv`
- Windows: `py tools/trial_report.py --site "Your site" --flights flights.csv`

It makes `trial_report.html`. Open it and read it first. Then you choose whether to send it to us.

## Good to know
- It will miss some drones and raise some false alerts. Keep your usual security running.
- Pictures and 15-second clips of alerts stay on your computer, in `.run/alerts`, for 30 days.
- To remove mainship, close its window and delete the folder.
