# systemd units

    cp deploy/systemd/goonj-*.service /etc/systemd/system/
    systemctl daemon-reload && systemctl enable --now goonj-api goonj-ui
    journalctl -u goonj-api -f          # or the Usage page > Server log

They start on boot and restart after a crash. Do not also run ./start_eleven.sh by hand while they are enabled.
