#!/usr/bin/env python3

import argparse
import fcntl
import html
import json
import os
from pathlib import Path
import re
import select
import subprocess
import struct
import sys
import termios
import time
import tty
import unicodedata


POLL_INTERVAL = 0.25
PLAYER_POLL_INTERVAL = 1
WEATHER_POLL_INTERVAL = 15 * 60
NOTIFICATION_DURATION = 5
SERIAL_PATTERN = "usb-Raspberry_Pi_Pico_*-if*"
TAG_PATTERN = re.compile(r"<[^>]*>")
SPACE_PATTERN = re.compile(r"\s+")


def clean_text(value, fallback=""):
    text = html.unescape(TAG_PATTERN.sub(" ", value or fallback))
    text = SPACE_PATTERN.sub(" ", text).strip()
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().strip()


def latest_notification():
    result = subprocess.run(
        ["makoctl", "list", "-j"],
        check=True,
        capture_output=True,
        text=True,
        timeout=2,
    )
    notifications = json.loads(result.stdout)
    return notifications[0] if notifications else None


def notification_payload(notification):
    title = clean_text(notification.get("summary"), "Notificacao")[:240]
    body = clean_text(
        notification.get("body"), notification.get("app_name", "")
    )[:240]
    return f"{title}\t{body}\n".encode("ascii")


def spotify_payload():
    result = subprocess.run(
        [
            "playerctl",
            "--player=spotify",
            "metadata",
            "--format",
            "{{status}}\t{{title}}\t{{artist}}",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=2,
    )
    if result.returncode != 0:
        return None

    parts = result.stdout.strip().split("\t", 2)
    if len(parts) != 3:
        return None

    status, title, artist = parts
    labels = {"Playing": "PLAY", "Paused": "PAUSE", "Stopped": "STOP"}
    title = clean_text(title, "Spotify")[:240]
    artist = clean_text(artist, "Spotify")[:240]
    return f"{labels.get(status, status.upper())} {title}\t{artist}\n".encode("ascii")


def weather_status():
    result = subprocess.run(
        ["omarchy", "weather", "status"],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if result.returncode != 0:
        return None

    status = clean_text(result.stdout)
    temperature = re.search(r"\bTemp ([+-]?\d+)C\b", status)
    wind = re.search(r"\bWind (\d+km/h)\b", status)
    if not temperature:
        return None

    weather = f"{temperature.group(1)}C"
    if wind:
        weather += f" Vento {wind.group(1)}"
    return weather


def clock_payload(weather):
    current = time.localtime()
    return (
        f"{current.tm_hour:02d}:{current.tm_min:02d} "
        f"{current.tm_mday:02d}/{current.tm_mon:02d}/{current.tm_year % 100:02d}\t"
        f"{weather or 'Sem previsao'}\n"
    ).encode("ascii")


def find_data_port(explicit_device=None):
    if explicit_device:
        return Path(explicit_device)

    devices = sorted(Path("/dev/serial/by-id").glob(SERIAL_PATTERN))
    data_devices = [device for device in devices if not device.name.endswith("-if00")]
    if not data_devices:
        raise FileNotFoundError("porta serial de dados do teclado nao encontrada")
    return data_devices[0]


def send(payload, device):
    fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        tty.setraw(fd)
        fcntl.ioctl(fd, termios.TIOCMBIS, struct.pack("I", termios.TIOCM_DTR))
        time.sleep(0.1)
        while select.select([fd], [], [], 0)[0]:
            os.read(fd, 64)

        written = 0
        while written < len(payload):
            written += os.write(fd, payload[written:])
        termios.tcdrain(fd)

        deadline = time.monotonic() + 1
        response = bytearray()
        while time.monotonic() < deadline:
            readable, _, _ = select.select([fd], [], [], deadline - time.monotonic())
            if readable:
                response.extend(os.read(fd, 64))
                if b"OK\n" in response:
                    return

        if response:
            raise RuntimeError(f"resposta inesperada do teclado: {bytes(response)!r}")
        raise TimeoutError("teclado nao confirmou a notificacao")
    finally:
        os.close(fd)


def signature(notification):
    return (
        notification.get("id"),
        notification.get("summary"),
        notification.get("body"),
    )


def run(args):
    previous_notification = None
    displayed = None
    notification_until = 0
    next_player_poll = 0
    next_weather_poll = 0
    player = None
    weather = None
    last_error = None

    while True:
        try:
            now = time.monotonic()
            notification = latest_notification()
            current = signature(notification) if notification else None

            if notification and current != previous_notification:
                payload = notification_payload(notification)
                if args.dry_run:
                    print(payload.decode("ascii").rstrip())
                else:
                    send(payload, find_data_port(args.device))
                previous_notification = current
                displayed = ("notification", current)
                notification_until = now + NOTIFICATION_DURATION
                last_error = None

            if now >= next_player_poll:
                next_player_poll = now + PLAYER_POLL_INTERVAL
                player = spotify_payload()

            if now >= next_weather_poll:
                next_weather_poll = now + WEATHER_POLL_INTERVAL
                updated_weather = weather_status()
                if updated_weather:
                    weather = updated_weather

            if now >= notification_until:
                source = "player" if player else "clock"
                payload = player if player else clock_payload(weather)
                current_display = (source, payload)
                if displayed != current_display:
                    if args.dry_run:
                        print(payload.decode("ascii").rstrip())
                    else:
                        send(payload, find_data_port(args.device))
                    displayed = current_display
                    last_error = None

            if args.once:
                return 0
        except (OSError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as error:
            if str(error) != last_error:
                print(f"notification-bridge: {error}", file=sys.stderr, flush=True)
                last_error = str(error)
            if args.once:
                return 1

        time.sleep(POLL_INTERVAL)


def parse_args():
    parser = argparse.ArgumentParser(
        description="Envia notificacoes do Mako para o LCD do teclado."
    )
    parser.add_argument("--device", help="porta serial de dados do CircuitPython")
    parser.add_argument("--once", action="store_true", help="envia uma vez e encerra")
    parser.add_argument("--dry-run", action="store_true", help="mostra sem enviar")
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit(run(parse_args()))
