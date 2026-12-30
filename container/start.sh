#!/bin/sh
# Runs as long as the container: a browser that Claude uses, on a screen that the owner can open with ./gubschi browser.
# Everything listens only inside the container.
export DISPLAY=:1
profile=$HOME/.config/chromium
rm -f /tmp/.X1-lock /tmp/.X11-unix/X1 "$profile"/Singleton*  # left over if the container was killed
umask 077
head -c 100 /dev/urandom | base64 | tr -dc a-zA-Z0-9 | head -c 8 > /tmp/screen-password  # VNC uses only 8 characters
vncpasswd -f < /tmp/screen-password > /tmp/screen-password.vnc
umask 022

# Close the browser properly: on a signal alone it would lose the logins of the last 30 seconds
stop() {
    trap - TERM
    timeout 4 node --experimental-websocket -e '
        fetch("http://127.0.0.1:9222/json/version").then(r => r.json()).then(v => {
            const browser = new WebSocket(v.webSocketDebuggerUrl)
            browser.onopen = () => browser.send(JSON.stringify({id: 1, method: "Browser.close"}))
            browser.onclose = () => process.exit()
        })' > /dev/null 2>&1
    for i in 1 2 3 4 5 6 7 8; do pgrep -x chromium > /dev/null || break; sleep 0.5; done
    exit
}
trap stop TERM

keep() { while true; do "$@" > /dev/null 2>&1; sleep 2; done; }
keep Xvnc :1 -geometry 1280x800 -depth 24 -localhost -rfbport 5900 -SecurityTypes VncAuth -PasswordFile /tmp/screen-password.vnc &
while [ ! -e /tmp/.X11-unix/X1 ]; do sleep 0.1; done
keep openbox &
keep websockify --web /usr/share/novnc 127.0.0.1:6080 127.0.0.1:5900 &
# --no-sandbox: Docker does not allow Chromium's own sandbox. --restore-last-session: also keeps logins that would end with the browser
keep chromium --no-sandbox --test-type --disable-dev-shm-usage --no-first-run --password-store=basic --start-maximized \
    --restore-last-session --hide-crash-restore-bubble --user-data-dir="$profile" \
    --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222 &

# Claude's own services: every program in ~/services is started, and started again when it ends
rm -rf /tmp/services
mkdir -p /tmp/services "$HOME/services"
while true; do
    for program in "$HOME"/services/*; do
        log=/tmp/services/$(basename "$program").log
        [ -f "$program" ] && [ -x "$program" ] && [ ! -e "$log.running" ] || continue
        touch "$log.running"
        ( "$program" > "$log" 2>&1 < /dev/null; echo "ended with $?" >> "$log"; rm -f "$log.running" ) &
    done
    sleep 10 &
    wait $!
done
