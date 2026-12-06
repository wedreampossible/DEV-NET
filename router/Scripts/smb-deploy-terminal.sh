#!/bin/sh
# Start the wired launcher using wilko-pc's system Python and keep an output-only
# transcript, including errors that occur before the Python deployment log opens.
set -eu
umask 077
project=/home/wilko/WILKO-SmartWAN
cd "$project"
log=$(/usr/bin/mktemp "$project/Reports/SMB-SHARE/terminal-XXXXXXXX.log")
printf 'Private terminal output: %s\n' "$log"
if [ ! -t 0 ] || [ ! -t 1 ]; then
    echo 'HOLD Open a regular interactive terminal on wilko-pc and run this command there.' | /usr/bin/tee "$log" >&2
    exit 1
fi
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
exec /usr/bin/script --quiet --flush --return --echo never --log-out "$log" \
    --command 'exec /usr/bin/python3 -IB /home/wilko/WILKO-SmartWAN/Scripts/smb-deploy-wired.py'
