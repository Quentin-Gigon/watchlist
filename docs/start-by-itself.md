# Start Watchlist with your computer

Docker does this for you: `docker compose up -d` keeps Watchlist running after a restart. Without Docker, use what your system offers. Replace `/path/to/watchlist` with the full path to the folder you downloaded.

## macOS

Keep that folder out of Desktop, Documents and Downloads. macOS does not let programs that start by themselves read those.

Save this as `~/Library/LaunchAgents/watchlist.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>watchlist</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>/path/to/watchlist/watchlist</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardErrorPath</key>
  <string>/tmp/watchlist.log</string>
</dict>
</plist>
```

Then run:

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/watchlist.plist
```

After an update, restart it with `launchctl kickstart -k gui/$(id -u)/watchlist`. To stop it for good, run `launchctl bootout gui/$(id -u)/watchlist` and delete the file.

## Linux

Save this as `~/.config/systemd/user/watchlist.service`:

```ini
[Unit]
Description=Watchlist

[Service]
ExecStart=/usr/bin/python3 /path/to/watchlist/watchlist
Restart=on-failure

[Install]
WantedBy=default.target
```

Then run:

```sh
systemctl --user enable --now watchlist
```

After an update, restart it with `systemctl --user restart watchlist`. To keep it running while you are signed out, run `loginctl enable-linger` once.

## Windows

Press Windows+R and open `shell:startup`. In that folder, create a shortcut with this target:

```
pyw "C:\path\to\watchlist\watchlist"
```

`pyw` runs it without a window. To stop it, end the Python process in the Task Manager.
