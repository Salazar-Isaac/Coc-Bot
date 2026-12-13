import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bot import config
from bot.actions import loot as loot_action, upgrades, walls
from bot.actions.loot import _read_scout_number, _record_resource_change
from bot.flow import option_flow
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
    def test_panel_navigation_resets_stale_scroll_position(self):
        bot = object()

        with patch.object(walls.panel, "_scroll", side_effect=[True, True, False]) as scroll:
            self.assertTrue(walls.panel._scroll_to_top(bot))

        self.assertEqual(scroll.call_count, 3)
        self.assertTrue(all(call.kwargs == {"up": True} for call in scroll.call_args_list))

    def test_reads_screenshot_two_row_buttons_and_separate_upgrade_tap_positions(self):
        boxes = [
            (530, 840, 40, 22), (670, 840, 70, 30), (810, 840, 90, 30),
            (520, 985, 60, 25), (675, 985, 60, 25), (825, 985, 60, 25),
        ]
        texts = ["Info", "Select Row", "Upgrade More", "Upgrade", "Upgrade", "Upgrade"]

        with patch.object(walls.panel.space, "region", side_effect=lambda *box: box), \
                patch.object(walls.panel.space, "s", side_effect=lambda value: value), \
                patch.object(walls.panel, "_detect", return_value=boxes), \
                patch.object(walls.panel, "_line", side_effect=texts):
            bar = walls.read_bar(object())

        self.assertEqual(bar["slots"], [550, 705, 855])
        self.assertEqual(bar["more"], 855)
        self.assertEqual(bar["ups"], [550, 705, 855])
        self.assertEqual(bar["up_y"], {550: 985, 705: 985, 855: 985})
        self.assertEqual(bar["up_tap_y"], {550: 961, 705: 961, 855: 961})
        self.assertEqual(bar["y"], 816)
        self.assertEqual(bar["title"], (453, 698, 500, 50))

    def test_reads_multi_select_from_action_row_not_upgrade_labels(self):
        boxes = [
            (360, 840, 80, 22), (480, 840, 20, 22), (550, 840, 60, 22),
            (700, 840, 60, 22), (850, 840, 60, 22), (1000, 840, 60, 22),
        ]
        texts = ["Remove Wall", "10", "Add Wall", "Upgrade", "Upgrade", "Upgrade"]

        with patch.object(walls.panel.space, "region", side_effect=lambda *box: box), \
                patch.object(walls.panel.space, "s", side_effect=lambda value: value), \
                patch.object(walls.panel, "_detect", return_value=boxes), \
                patch.object(walls.panel, "_line", side_effect=texts):
            bar = walls.read_bar(object())

        self.assertEqual(bar["slots"], [400, 490, 580])
        self.assertTrue(bar["multi"])
        self.assertIsNone(bar["more"])
        self.assertEqual(bar["ups"], [730, 880, 1030])

    def test_reads_multi_select_when_upgrade_labels_are_on_a_lower_row(self):
        boxes = [
            (507, 825, 87, 21), (656, 835, 99, 22), (811, 835, 100, 23),
            (503, 976, 99, 24), (658, 977, 100, 23), (812, 977, 98, 23),
        ]
        texts = ["Remove", "Add Wall", "Add Wall", "Upgrade", "Upgrade", "Upgrade"]

        with patch.object(walls.panel.space, "region", side_effect=lambda *box: box), \
                patch.object(walls.panel.space, "s", side_effect=lambda value: value), \
                patch.object(walls.panel, "_detect", return_value=boxes), \
                patch.object(walls.panel, "_line", side_effect=texts):
            bar = walls.read_bar(object())

        self.assertTrue(bar["multi"])
        self.assertIsNone(bar["more"])
        self.assertEqual(bar["slots"], [550, 705, 861])
        self.assertEqual(bar["ups"], [552, 708, 861])
        self.assertEqual(bar["up_y"], {552: 976, 708: 977, 861: 977})

    def test_discards_truncated_button_price_ocr(self):
        bar = {"up_y": {100: 100}, "label_y": 100}

        with patch.object(walls.space, "s", side_effect=lambda value: value), \
                patch.object(walls.vision.digits, "read", return_value=0), \
                patch.object(walls.vision.text_reader, "read_line", return_value=("0000", 0.9)), \
                patch.object(walls, "_resource", return_value="elixir"):
            readings, resource = walls._price(object(), bar, 100)

        self.assertEqual(readings, [])
        self.assertEqual(resource, "elixir")

    def test_reads_button_price_without_including_the_resource_coin(self):
        frame = object()
        bar = {"up_y": {100: 100}, "label_y": 100}

        with patch.object(walls.space, "s", side_effect=lambda value: value), \
                patch.object(walls.vision.digits, "read", return_value=None), \
                patch.object(walls.vision.text_reader, "read_line",
                             side_effect=[("0000", 0.6), ("10 000 000", 0.8)]) as read_line, \
                patch.object(walls, "_resource", return_value="elixir"):
            readings, resource = walls._price(frame, bar, 100, expected=10_000_000)

        self.assertEqual(readings, [10_000_000])
        self.assertEqual(resource, "elixir")
        self.assertEqual([call.args[1] for call in read_line.call_args_list],
                         [(35, 16, 104, 36), (35, 16, 100, 36)])

    def test_infers_add10_position_when_its_label_is_not_detected(self):
        boxes = [
            (360, 840, 80, 22), (550, 840, 60, 22),
            (700, 840, 60, 22), (850, 840, 60, 22), (1000, 840, 60, 22),
        ]
        texts = ["Remove Wall", "Add Wall", "Upgrade", "Upgrade", "Upgrade"]

        with patch.object(walls.panel.space, "region", side_effect=lambda *box: box), \
                patch.object(walls.panel.space, "s", side_effect=lambda value: value), \
                patch.object(walls.panel, "_detect", return_value=boxes), \
                patch.object(walls.panel, "_line", side_effect=texts):
            bar = walls.read_bar(object())

        self.assertTrue(bar["multi"])
        self.assertEqual(bar["slots"], [400, 490, 580])

    def test_selected_count_can_be_verified_from_upgrade_price_when_title_ocr_misses_it(self):
        bot = SimpleNamespace(shot=lambda: object(), sleep=lambda _seconds: None)
        bar = {"title": (0, 0, 10, 10)}

        with patch.object(walls, "_title", return_value="Wall (Level19)"), \
                patch.object(walls, "_upgrade_buttons", return_value={"elixir": 700}), \
                patch.object(walls, "_price", return_value=([16_000_000], "elixir")):
            count = walls._selected(bot, bar, tries=1, per=8_000_000, res="elixir")

        self.assertEqual(count, 2)

    def test_batch_uses_visual_multi_state_when_title_count_is_missing(self):
        taps = []
        bot = SimpleNamespace(tap=lambda *args, **kwargs: taps.append((args, kwargs)), shot=lambda: object(),
                              sleep=lambda _seconds: None, save_error=lambda _name: None)
        row = {"name": "Wall x 9", "cost": 8_000_000}
        normal = {"slots": [550, 705, 855], "more": 855, "multi": False,
                  "texts": ["Info", "Select Row", "Upgrade More"], "y": 800,
                  "ups": [550, 705, 855], "up_y": {550: 985, 705: 985, 855: 985},
                  "up_tap_y": {550: 961, 705: 961, 855: 961}}
        multi = dict(normal, more=None, multi=True, texts=["Remove Wall", "Add Wall", "Add Wall"])

        with patch.object(walls, "_select_wall_controls", return_value=(normal, "Wall (Level18)")), \
                patch.object(walls, "read_bar", return_value=multi), \
                patch.object(walls, "_title", return_value="Wall (Level18)"), \
                patch.object(walls, "_upgrade_buttons", return_value={"elixir": 705}), \
                patch.object(walls, "_price", return_value=([8_000_000], "elixir")), \
                patch.object(walls, "_selected", side_effect=[1, 2]), \
                patch.object(walls.time, "monotonic", side_effect=[0, 1]), \
                patch.object(walls, "_okay", return_value=True), \
                patch.object(walls, "_remember_unit_price"):
            bought = walls.batch(bot, row, "elixir", 2, 16_000_000, {}, {"name": "Test account"})

        self.assertEqual(bought, 2)
        self.assertEqual(len(taps), 3)

    def test_confirmation_cancels_when_game_total_differs_from_verified_total(self):
        taps = []
        bot = SimpleNamespace(wait=lambda *_args, **_kwargs: True, frame=object(),
                              tap_point=lambda point: taps.append(point), sleep=lambda _seconds: None,
                              save_error=lambda _name: None)

        with patch.object(walls.vision.text_reader, "read_line",
                          return_value=("Walls For 8,000,000 Elixir?", 0.9)):
            confirmed = walls._okay(bot, "elixir", 16_000_000, 20_000_000)

        self.assertFalse(confirmed)
        self.assertEqual(taps, ["dialog.cancel"])

    def test_confirmation_accepts_exact_resource_and_amount(self):
        taps = []
        bot = SimpleNamespace(wait=lambda *_args, **_kwargs: True, frame=object(), shot=lambda: object(),
                              tap_point=lambda point: taps.append(point), sleep=lambda _seconds: None)

        with patch.object(walls.vision.text_reader, "read_line",
                          return_value=("Walls For 16,000,000 Elixir?", 0.9)), \
                patch.object(walls.vision, "find", side_effect=[False, True]):
            confirmed = walls._okay(bot, "elixir", 16_000_000, 20_000_000)

        self.assertTrue(confirmed)
        self.assertEqual(taps, ["dialog.okay"])

    def test_retries_row_tap_when_wall_controls_do_not_appear(self):
        bot = SimpleNamespace(sleep=lambda _seconds: None, shot=lambda: None)
        row = {"name": "Wall x108", "cost": 10_000_000}
        bar = {"more": 900, "multi": False, "slots": [500, 700, 900], "texts": ["Info", "Select Row",
                                                                        "Upgrade More", "Upgrade"]}
        bars = {}

        with patch.object(walls.panel, "goto_row", return_value=True) as goto_row, \
                patch.object(walls, "read_bar", side_effect=[None, None, None, bar]), \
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

    def test_scans_wall_x10_price_as_its_own_row_when_next_price_is_nearby(self):
        frame = object()
        wall_name = (1480, 110, 90, 18)
        first_price = (1840, 130, 40, 15)
        next_name = (1480, 145, 90, 18)
        next_price = (1840, 165, 40, 15)
        boxes = [wall_name, first_price, next_name, next_price]
        text = {wall_name: "Wall x 10", first_price: "8 000 000",
                next_name: "Wall x 4", next_price: "4 000 000"}

        with patch.object(walls.panel.space, "region", side_effect=lambda *box: box), \
                patch.object(walls.panel.space, "s", side_effect=lambda value: value), \
                patch.object(walls.panel.space, "point", side_effect=lambda x, y: (x, y)), \
                patch.object(walls.panel, "_detect", return_value=boxes), \
                patch.object(walls.panel, "_line", side_effect=lambda _frame, box: text[box]), \
                patch.object(upgrades, "_resource_right", return_value="elixir"), \
                patch.object(walls.village, "_is_red", return_value=False), \
                patch.object(walls.panel.vision.digits, "read", side_effect=[8_000_000, 4_000_000]):
            rows, _ = walls.panel.read_page(frame, want_name=lambda row: row["timeless"])

        self.assertEqual([(row["name"], row["cost"], row["timeless"]) for row in rows],
                         [("Wall x 10", 8_000_000, True), ("Wall x 4", 4_000_000, True)])

    def test_reads_wall_price_with_text_ocr_when_digit_templates_miss(self):
        frame = object()
        wall_name, price = (1480, 110, 90, 18), (1840, 130, 40, 15)
        texts = {wall_name: "Wall x 9", price: "8 000 000"}

        with patch.object(walls.panel.space, "region", side_effect=lambda *box: box), \
                patch.object(walls.panel.space, "s", side_effect=lambda value: value), \
                patch.object(walls.panel.space, "point", side_effect=lambda x, y: (x, y)), \
                patch.object(walls.panel, "_detect", return_value=[wall_name, price]), \
                patch.object(walls.panel, "_line", side_effect=lambda _frame, box: texts[box]), \
                patch.object(upgrades, "_resource_right", return_value="gold"), \
                patch.object(walls.village, "_is_red", return_value=False), \
                patch.object(walls.panel.vision.digits, "read", return_value=None), \
                patch.object(walls.panel.vision.text_reader, "read_line",
                             return_value=("8 000 000", 0.9)):
            rows, _ = walls.panel.read_page(frame, want_name=lambda row: row["timeless"])

        self.assertEqual([(row["name"], row["cost"]) for row in rows], [("Wall x 9", 8_000_000)])

    def test_affordable_wall_x10_is_selected_for_the_wall_test(self):
        row = {"name": "Wall x 10", "base": "wall", "cost": 8_000_000, "res": "elixir", "page": 0}
        data = {"rows": [row], "first": 0, "sorted": True, "complete": False}

        with patch.object(walls.panel, "scan", return_value=data):
            selected, _ = walls.cheapest_row(object(), {"gold": 12_000_000, "elixir": 27_500_000},
                                             {"name": "Test account"})

        self.assertIs(selected, row)

    def test_inventory_scan_keeps_different_wall_rows_with_same_price(self):
        first = {"name": "Wall x 10", "base": "wall", "cost": 8_000_000,
                 "res": "gold", "red": False, "new": False, "timeless": True}
        second = dict(first, name="Wall x 4")
        third = dict(first, name="Wall x 2")
        bot = SimpleNamespace(shot=lambda: object())

        with patch.object(walls.panel, "open_menu", return_value=True), \
                patch.object(walls.panel, "ensure_sorted", return_value=True), \
                patch.object(walls.panel, "read_page", side_effect=[([first, second], []), ([first, third], [])]), \
                patch.object(walls.panel, "_scroll", side_effect=[True, False]), \
                patch.object(walls.control, "checkpoint"):
            result = walls.panel.scan(bot, walls.MAIN, {}, need=(), full=True,
                                      want=lambda _row: True)

        self.assertEqual([row["name"] for row in result["rows"]], ["Wall x 10", "Wall x 4", "Wall x 2"])


class WallTestOptionTests(unittest.TestCase):
    def test_test_option_runs_one_verbose_batch_without_retry(self):
        bot = SimpleNamespace(settings={"option": "test_walls"}, status=lambda **_kwargs: None)
        ctx = SimpleNamespace(cfg={"walls": {}})
        account = {"name": "Test account"}

        with patch.object(flow_mode, "with_recovery", side_effect=lambda _bot, _label, fn, **_kwargs: fn()) as recover, \
                patch.object(walls, "run") as run:
            flow_mode._run_step(bot, ctx, "walls", account)

        self.assertEqual(option_flow("test_walls"), ["walls"])
        run.assert_called_once_with(bot, account, max_batches=walls.MAX_BATCHES, verbose=True)
        self.assertEqual(recover.call_args.kwargs["attempts"], 1)


class WallProgressTests(unittest.TestCase):
    def test_estimates_remaining_wall_cost_and_rejects_incomplete_rows(self):
        rows = [
            {"base": "wall", "name": "Wall x 10", "cost": 8_000_000},
            {"base": "wall", "name": "Wall x 6", "cost": 6_000_000},
            {"base": "goldmine", "name": "Gold Mine x 2", "cost": 7_000_000},
        ]

        self.assertEqual(walls.estimate_gold_needed(rows), (116_000_000, 16))
        self.assertEqual(walls.estimate_gold_needed([{"base": "wall", "name": "Wall x 10", "cost": None}]),
                         (None, None))

    def test_remembers_confirmed_wall_unit_price_separately_per_profile(self):
        bot = SimpleNamespace(settings={"profile": "pc-1920x1080"}, state={})
        account = {"name": "Test account"}

        walls._remember_unit_price(bot, account, 18, 8_000_000, "gold")
        bot.settings["profile"] = "tablet"
        walls._remember_unit_price(bot, account, 18, 6_000_000, "elixir")

        progress = bot.state["wall_progress"]
        self.assertEqual(progress["pc-1920x1080"]["accounts"]["Test account"]["unit_prices"]["18"]["gold"],
                         8_000_000)
        self.assertEqual(progress["tablet"]["accounts"]["Test account"]["unit_prices"]["18"]["elixir"], 6_000_000)

    def test_estimate_uses_remaining_count_after_confirmed_purchases(self):
        rows = [{"base": "wall", "name": "Wall x 10", "remaining_count": 4, "cost": 8_000_000}]

        self.assertEqual(walls.estimate_gold_needed(rows), (32_000_000, 4))

    def test_run_scans_inventory_once_and_spends_both_resources_across_all_wall_rows(self):
        bot = SimpleNamespace(settings={"profile": "pc", "steps": {"walls": {"keep_gold": 0}}},
                              state={}, stats={}, status=lambda **_kwargs: None, save_error=lambda _name: None)
        account = {"name": "Test account"}
        resources = {"gold": 10_000, "elixir": 3_000}
        rows = [
            {"name": "Wall x 10", "base": "wall", "cost": 100, "red": False, "page": 0},
            {"name": "Wall x 4", "base": "wall", "cost": 1_000, "red": False, "page": 0},
        ]
        data = {"rows": rows, "complete": True, "sorted": True}
        purchases = []

        def fake_batch(_bot, row, resource, want, _money, _bars, _account, **_kwargs):
            purchases.append((row["name"], resource, want))
            return want

        with patch.object(walls, "go_home", return_value=True), \
                patch.object(walls.upgrades, "refuse", return_value=False), \
                patch.object(walls.loot, "home_resources", return_value=resources), \
                patch.object(walls.panel, "scan", return_value=data) as scan, \
                patch.object(walls, "batch", side_effect=fake_batch), \
                patch.object(walls.village, "close_menu"), \
                patch.object(walls.control, "checkpoint"), \
                patch.object(config, "save_state"):
            bought = walls.run(bot, account)

        self.assertEqual(scan.call_count, 1)
        self.assertEqual(bought, 14)
        self.assertEqual(purchases, [("Wall x 10", "elixir", 10), ("Wall x 4", "elixir", 2),
                                     ("Wall x 2", "gold", 2)])
        record = bot.state["wall_progress"]["pc"]["accounts"]["Test account"]
        self.assertEqual(record["gold_needed"], 0)
        self.assertEqual(record["walls_remaining"], 0)


if __name__ == "__main__":
    unittest.main()
