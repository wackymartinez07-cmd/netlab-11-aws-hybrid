"""Negative controls against copies of the rendered artifact; run build first."""

import json
import unittest
from copy import deepcopy
from pathlib import Path

from lab import PLAN, check_intent, prefixes_for, validate_plan


class PlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.intent = json.loads(Path("intent.json").read_text())
        cls.prefixes = prefixes_for(cls.intent)
        cls.original = json.loads(PLAN.read_text())

    def setUp(self):
        self.plan = deepcopy(self.original)
        self.hosts = [d for d in self.plan["devices"] if d["model"] in ("PC-PT", "Server-PT")]

    def reject(self, field):
        with self.assertRaisesRegex(ValueError, field):
            validate_plan(self.plan, self.prefixes)

    def test_switch_port_already_used(self):
        ends = [(link, side) for link in self.plan["links"] for side in "ab"
                if link["device_" + side] == "SW1"]
        (a, x), (b, y) = ends[:2]
        b["port_" + y] = a["port_" + x]
        self.reject("SW1.port.*reused")

    def test_duplicate_endpoint(self):
        self.hosts[1]["interfaces"].update(self.hosts[0]["interfaces"])
        self.reject(self.hosts[1]["name"] + ".interfaces: duplicate IP")

    def test_unreachable_gateway(self):
        self.hosts[0]["gateway"] = "192.0.2.254"
        self.reject(self.hosts[0]["name"] + ".gateway")

    def test_unknown_command_target(self):
        self.plan["extra_cli"]["missing"] = ["exit"]
        self.reject("extra_cli.*missing")

    def test_multiline_command(self):
        self.plan["extra_cli"]["R1"] = ["exit\nreload"]
        self.reject("R1.extra_cli")

    def test_bad_site_size(self):
        with self.assertRaisesRegex(ValueError, "site_cidr"):
            check_intent(dict(self.intent, site_cidr="10.0.0.0/24"))

    def test_repeated_lan(self):
        with self.assertRaisesRegex(ValueError, "lan_ids"):
            check_intent(dict(self.intent, lan_ids=[10] * len(self.intent["lan_ids"])))

    def test_off_link_next_hop(self):
        self.plan["static_routes"][0]["next_hop"] = "192.0.2.1"
        self.reject("next_hop")

    def test_vpc_overlaps_site(self):
        with self.assertRaisesRegex(ValueError, "vpc_cidr.*overlap"):
            check_intent(dict(self.intent, vpc_cidr=self.intent["site_cidr"]))
