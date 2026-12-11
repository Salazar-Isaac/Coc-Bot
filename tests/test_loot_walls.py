import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bot import config
from bot.actions import loot as loot_action, upgrades, walls
from bot.actions.loot import _read_scout_number, _record_resource_change
from bot.modes import flow as flow_mode


class LootWallsTests(unittest.TestCase):
    def test_unknown_town_hall_uses_measured_storage_capacity(self):
        settings = {
            "loot": {"full_mode": "table", "full_margin": {"gold": 500_000, "elixir": 500_000}},
            "full_at": config.DEFAULT_FULL_AT,
        }
        account = {"th": 0, "capacity": {"gold": 20_000_000, "elixir": 18_000_000}}

        self.assertEqual(config.full_at(settings, account, "gold"), 19_500_000)
        self.assertEqual(config.full_at(settings, account, "elixir"), 17_500_000)

    def test_known_town_hall_keeps_its_configured_threshold(self):
        settings = {
            "loot": {"full_mode": "table", "full_margin": {"elixir": 500_000}},
            "full_at": {"17": {"elixir": 12_000_000}},
        }
        account = {"th": 17, "capacity": {"elixir": 20_000_000}}

        self.assertEqual(config.full_at(settings, account, "elixir"), 12_000_000)

    def test_attack_resource_changes_are_accumulated_and_unreadable_values_skipped(self):
        class FakeBot:
            def __init__(self):
                self.stats = {"loot": {"gold": 0, "elixir": 0, "dark": 0}}

        bot = FakeBot()
        changes = _record_resource_change(
            bot,
            {"gold": 100, "elixir": 200, "dark": None},
            {"gold": 150, "elixir": 180, "dark": 10},
        )

        self.assertEqual(changes, {"gold": 50, "elixir": -20})
        self.assertEqual(bot.stats["loot"], {"gold": 50, "elixir": -20, "dark": 0})


class ScoutLootOCRTests(unittest.TestCase):
    def test_reads_amount_without_appending_cupcake_multiplier(self):
        frame = object()
        region = (78, 112, 230, 32)
        with patch.object(loot_action.vision.digits, "read", return_value=None), \
                patch.object(loot_action.vision.text_reader, "read_line",
                             return_value=("1 274 918 .* 2x", 0.9)) as read_line:
            value = _read_scout_number(frame, region)

        self.assertEqual(value, 1_274_918)
        read_line.assert_called_once_with(frame, (78, 112, 150, 32))

    def test_does_not_accept_low_confidence_ocr_for_scout_value(self):
        with patch.object(loot_action.vision.digits, "read", return_value=None), \
                patch.object(loot_action.vision.text_reader, "read_line",
                             return_value=("1 274 918", 0.5)):
            self.assertIsNone(_read_scout_number(object(), (78, 112, 230, 32)))


class LootWallsAccountIdentityTests(unittest.TestCase):
    def test_resolves_open_player_alias_before_wall_safety_check(self):
        account = {"name": "Saved account", "player": "BDoubleAgentTaco", "role": "loot"}
        bot = SimpleNamespace(current_acc=None, current_account=None, accounts=[account])

        with patch.object(flow_mode.account_actions, "read_player", return_value="DoubleAgentTaco"):
            resolved = flow_mode._loot_walls_account(bot)
            self.assertIs(resolved, account)
            self.assertFalse(upgrades.refuse(bot, resolved, "wall upgrades", allow_protected=True))

    def test_ambiguous_player_identity_stays_unknown(self):
        accounts = [
            {"name": "First", "player": "DoubleAgentTaco", "role": "loot"},
            {"name": "Second", "player": "BDoubleAgentTaco", "role": "loot"},
        ]
        bot = SimpleNamespace(current_acc=None, current_account=None, accounts=accounts)

        with patch.object(flow_mode.account_actions, "read_player", return_value="DoubleAgentTaco"):
            with self.assertLogs("bot", level="WARNING"):
                resolved = flow_mode._loot_walls_account(bot)

        self.assertEqual(resolved["name"], "Current account")
        self.assertNotIn("player", resolved)


class WallRowSelectionTests(unittest.TestCase):
    def test_retries_row_tap_when_wall_controls_do_not_appear(self):
        bot = SimpleNamespace(sleep=lambda _seconds: None, shot=lambda: None)
        row = {"name": "Wall x108", "cost": 10_000_000}
        bar = {"more": 900, "slots": [500, 700, 900, 1100], "texts": ["Info", "Select Row",
                                                                        "Upgrade More", "Upgrade"]}
        bars = {}

        with patch.object(walls.panel, "goto_row", return_value=True) as goto_row, \
                patch.object(walls, "read_bar", side_effect=[None, None, bar]), \
                patch.object(walls, "_title", return_value="Wall (Level 20)"):
            selected, title = walls._select_wall_controls(bot, row, {}, bars)

        self.assertIs(selected, bar)
        self.assertEqual(title, "Wall (Level 20)")
        self.assertEqual(goto_row.call_count, 2)

    def test_batch_passes_account_to_wall_row_selection(self):
        bot = SimpleNamespace(save_error=lambda _name: None)
        row = {"name": "Wall x108", "cost": 10_000_000}
        account = {"name": "Saved account"}
        bars = {}

        with patch.object(walls, "_select_wall_controls", return_value=(None, "")) as select_controls:
            self.assertEqual(walls.batch(bot, row, "gold", 1, 10_000_000, bars, account), 0)

        select_controls.assert_called_once_with(bot, row, account, bars)


if __name__ == "__main__":
    unittest.main()
