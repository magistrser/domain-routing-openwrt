import base64

import pytest

from action_plugins.openwrt_awg import parse_profile


def profile():
    # Synthetic test data, no actual client credentials.
    field = base64.b64encode(bytes(range(32))).decode()
    return f"""[Interface]
Address = 10.77.0.2/32
PrivateKey = {field}
DNS = 1.1.1.1
Jc = 4
Jmin = 40
Jmax = 70
S1 = 30
S2 = 50
H1 = 100
H2 = 101
H3 = 102
H4 = 103
[Peer]
PublicKey = {field}
Endpoint = vpn.example.org:51234
AllowedIPs = 0.0.0.0/0, ::/0
"""


def test_profile_maps_to_split_tunnel():
    interface, peer = parse_profile(profile())
    assert interface["addresses"] == ["10.77.0.2/32"]
    assert interface["awg_jmin"] == "40"
    assert peer["endpoint_port"] == "51234"
    assert peer["endpoint_host"] == "vpn.example.org"
    assert peer["allowed_ips"] == ["0.0.0.0/0"]
    assert peer["route_allowed_ips"] == "0"
    assert "dns" not in interface


@pytest.mark.parametrize(
    "line", ["PostUp = bad", "Endpoint = a:65536", "Bad = '$(id)'", "[Peer]"]
)
def test_profile_rejects_unexpected_or_duplicate_settings(line):
    with pytest.raises(ValueError):
        parse_profile(profile() + line + "\n")


def test_transport_does_not_pass_profile_in_command():
    from action_plugins.openwrt_awg import run_script

    class Connection:
        def exec_command(self, cmd, in_data, sudoable):
            assert cmd == "sh -s"
            assert b"test-input" in in_data
            assert not sudoable
            return 0, b"OK\n", b""

    assert run_script(Connection(), "echo test-input") == "OK"
