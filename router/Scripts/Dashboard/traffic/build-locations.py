"""Build the router's seekable IPv4 city index from DB-IP Lite's monthly CSV."""
import argparse
import csv
import gzip
import hashlib
import os
import socket
import struct
import tempfile
from pathlib import Path


def ipv4(text):
    return int.from_bytes(socket.inet_pton(socket.AF_INET, text), "big")


def build(source, destination, expected_sha1):
    # DB-IP publishes a checksum for the uncompressed CSV.
    with gzip.open(source, "rb") as stream:
        if hashlib.file_digest(stream, "sha1").hexdigest() != expected_sha1:
            raise ValueError("CSV differs from the DB-IP release checksum")
    offsets = {}
    names = bytearray()
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(b"DNG1" + bytes(4))
            count, previous = 0, -1
            with gzip.open(source, "rt", encoding="utf-8-sig", newline="") as stream:
                for start, end, _, country, region, city, *_ in csv.reader(stream):
                    if ":" in start or country in ("", "ZZ"):
                        continue
                    lo, hi = ipv4(start), ipv4(end)
                    if not previous < lo <= hi:
                        raise ValueError("Unordered IPv4 range")
                    previous = hi
                    place = ", ".join(dict.fromkeys(p.strip() for p in (city, region, country) if p.strip()))
                    if place not in offsets:
                        data = place.encode("utf-8")
                        offsets[place] = len(names)
                        names.extend(struct.pack(">H", len(data)) + data)
                    out.write(struct.pack(">III", lo, hi, offsets[place]))
                    count += 1
            if not count:
                raise ValueError("No IPv4 city records")
            out.write(names)
            out.seek(4)
            out.write(struct.pack(">I", count))
            out.flush()
            os.replace(temp, destination)
        finally:
            temp.unlink(missing_ok=True)
    print(f"{count:,} IPv4 ranges, {len(offsets):,} distinct locations, {destination.stat().st_size:,} bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_gz", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("csv_sha1")
    args = parser.parse_args()
    build(args.csv_gz, args.output, args.csv_sha1)
