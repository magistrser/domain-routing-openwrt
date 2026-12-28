"""Read a local AWG profile on the controller, never in Ansible variables."""

import base64
import configparser
import ipaddress
import re
import shlex
import uuid
from pathlib import Path

from ansible.plugins.action import ActionBase

LABEL = r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
HOST = re.compile(rf"{LABEL}(?:\.{LABEL})*")
OBFUSCATION = ("Jc", "Jmin", "Jmax", "S1", "S2", "H1", "H2", "H3", "H4")


def parse_profile(content):
    """Only import fields supported by this IPv4 policy and AWG protocol."""
    config = configparser.ConfigParser(
        interpolation=None, inline_comment_prefixes=("#",)
    )
    config.optionxform = str
    try:
        config.read_string(content)
    except configparser.Error:
        raise ValueError("Invalid or duplicate profile entry") from None
    if config.defaults() or set(config.sections()) != {"Interface", "Peer"}:
        raise ValueError("Expected one Interface and one Peer")
    local, remote = config["Interface"], config["Peer"]
    if set(local) - {"Address", "PrivateKey", "DNS", "ListenPort", "MTU", *OBFUSCATION}:
        raise ValueError("Unsupported interface option or AWG version")
    if set(remote) - {
        "AllowedIPs",
        "PublicKey",
        "PresharedKey",
        "Endpoint",
        "PersistentKeepalive",
    }:
        raise ValueError("Unexpected peer option")

    def key(data, name):
        value = data[name]
        if len(base64.b64decode(value, validate=True)) != 32:
            raise ValueError("Invalid key length")
        return value

    def number(value, lower, upper):
        if (
            not value.isascii()
            or not value.isdecimal()
            or not lower <= int(value) <= upper
        ):
            raise ValueError("Invalid numeric option")
        return value

    addresses = [
        ipaddress.ip_interface(item.strip()) for item in local["Address"].split(",")
    ]
    ipv4 = [str(address) for address in addresses if address.version == 4]
    if len(ipv4) != 1 or "0.0.0.0/0" not in map(
        str.strip, remote["AllowedIPs"].split(",")
    ):
        raise ValueError("One IPv4 address and an IPv4 default peer are required")
    host, _, port = remote["Endpoint"].rpartition(":")
    if not HOST.fullmatch(host) or len(host) > 253:
        raise ValueError("Expected a DNS name or IPv4 endpoint")
    interface = {"private_key": key(local, "PrivateKey"), "addresses": ipv4}
    for name in OBFUSCATION:
        interface["awg_" + name.lower()] = number(local[name], 0, 2**32 - 1)
    if int(local["Jmin"]) > int(local["Jmax"]):
        raise ValueError("Invalid jitter bounds")
    if "MTU" in local:
        interface["mtu"] = number(local["MTU"], 576, 65535)
    if "ListenPort" in local:
        interface["listen_port"] = number(local["ListenPort"], 1, 65535)
    peer = {
        "public_key": key(remote, "PublicKey"),
        "endpoint_host": host,
        "endpoint_port": number(port, 1, 65535),
        "route_allowed_ips": "0",
        "allowed_ips": ["0.0.0.0/0"],
        "persistent_keepalive": number(
            remote.get("PersistentKeepalive", "25"), 0, 65535
        ),
    }
    if "PresharedKey" in remote:
        peer["preshared_key"] = key(remote, "PresharedKey")
    return interface, peer


def run_script(connection, script):
    # No remote module file, environment variable or argv contains the profile.
    rc, stdout, _ = connection.exec_command(
        "sh -s", in_data=script.encode(), sudoable=False
    )
    lines = stdout.decode(errors="replace").strip().splitlines()
    if rc or not lines:
        # Only expose diagnostic labels produced by our scripts.
        labels = [
            line for line in lines if re.fullmatch(r"STEP [a-zA-Z0-9_ ./:-]+", line)
        ]
        raise RuntimeError(labels[-1] if labels else "No response from OpenWrt")
    return lines[-1]


def profile_commands(mode, path):
    if mode == "existing" and not path:
        return "use_existing"
    if mode != "config" or not path:
        raise ValueError("Choose existing without a file or config with a file")
    interface, peer = parse_profile(
        Path(path).expanduser().read_text(encoding="utf-8-sig")
    )
    commands = ["configure_client"]
    for prefix, options in (("network.awg0", interface), ('"network.$peer"', peer)):
        for name, value in options.items():
            kind = "list" if isinstance(value, list) else "scalar"
            if kind == "list":
                value = value[0]
            commands.append(f"put {prefix}.{name} {shlex.quote(value)} {kind}")
    if "preshared_key" not in peer:
        commands.append('unset_option "network.$peer.preshared_key"')
    return "\n".join(commands)


def validate(args):
    if args["tunnel"] != "awg" or args["resolver"] != "stubby":
        raise ValueError("This playbook requires AWG and Stubby")
    if args["country"] not in ("russia-inside", "russia-outside", "ukraine"):
        raise ValueError("country")
    for option in (
        "sources",
        "subnet_sources",
        "domains",
        "dns_exempt_ipv4",
        "warm_hosts",
    ):
        if not isinstance(args[option], list):
            raise TypeError(option)
    floors = args["minimum_subnets"]
    if not isinstance(floors, dict) or set(floors).difference(args["subnet_sources"]):
        raise ValueError("subnet_min_entries")
    for count in (args["minimum_primary"], *floors.values()):
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            raise ValueError("source minimum")
    if not isinstance(args["block_dns_853"], bool):
        raise TypeError("block_dns_853")
    for address in args["dns_exempt_ipv4"]:
        if (
            not isinstance(address, str)
            or str(ipaddress.IPv4Address(address)) != address
        ):
            raise ValueError("dns_exempt_ipv4")
    for url in args["sources"] + args["subnet_sources"]:
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+/[a-zA-Z0-9/._~-]+", url):
            raise ValueError("URL must be a public HTTPS file")
    for item in args["domains"] + args["warm_hosts"]:
        if not HOST.fullmatch(item) or "." not in item or len(item) > 253:
            raise ValueError("domain")
    if not re.fullmatch(r"[0-9*/,-]+(?: [0-9*/,-]+){4}", args["schedule"]):
        raise ValueError("schedule")


class ActionModule(ActionBase):
    _supports_check_mode = True
    _supports_async = False
    TRANSFERS_FILES = False

    def run(self, tmp=None, task_vars=None):
        result = super().run(tmp, task_vars)
        args = self._task.args
        if self._connection.transport != "ssh":
            return {"failed": True, "msg": "Use the Ansible SSH connection for OpenWrt"}
        try:
            validate(args)
            profile = profile_commands(args["mode"], args["profile"])
        except (ValueError, KeyError, TypeError, OSError):
            return {
                "failed": True,
                "msg": "Invalid AWG profile, mode, DNS policy, list source or schedule. Check the README.",
            }

        base = Path(__file__).resolve().parents[1] / "files"
        token = uuid.uuid4().hex
        header = "set -eu\numask 077\ntransaction=" + token + "\n"
        count = len(args["sources"]) + len(args["subnet_sources"])
        timeout = 120 + 20 * count + 12 * len(args["warm_hosts"])
        header += f"timeout={max(180, timeout)}\n"
        header += "check=" + ("1" if self._task.check_mode else "0") + "\n"
        for name in ("mode", "schedule", "service", "hotplug", "policy"):
            header += name + "=" + shlex.quote(args[name].rstrip()) + "\n"
        monitor = (base / "awg-watchdog.sh").read_text().rstrip()
        header += "monitor=" + shlex.quote(monitor) + "\n"
        script = (base / "openwrt.sh").read_text()
        script = script.replace("# PACKAGES", (base / "packages.sh").read_text())
        script = script.replace("# MANAGED_PROFILE", profile)
        script = script.replace("# WATCHDOG", (base / "rollback.sh").read_text())

        try:
            outcome = run_script(self._connection, header + script)
            if outcome == "PENDING":
                # Confirm over a second SSH command. If unreachable the router rolls back.
                outcome = run_script(
                    self._connection,
                    "set -eu\ntransaction="
                    + token
                    + "\n"
                    + (base / "confirm.sh").read_text(),
                )
            if self._task.check_mode and re.fullmatch(r"PLAN( [a-z_-]+)*", outcome):
                return {"changed": outcome != "PLAN", "msg": outcome}
            if outcome not in ("CHANGED", "UNCHANGED"):
                raise RuntimeError("Unexpected deployment status")
        except RuntimeError as error:
            return {
                "failed": True,
                "msg": f"OpenWrt stopped at {error}. Check rollback before retrying.",
            }
        result.update(changed=outcome == "CHANGED", msg=outcome)
        return result
