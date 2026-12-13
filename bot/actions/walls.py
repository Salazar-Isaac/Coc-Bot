"""Wall upgrades: many walls at once, paid with elixir first and then gold.

The Build panel (sorted "Cost Min") lists the walls per level, priced per wall and without a time
("Wall x 216 - 20,000"). Tapping that row selects a wall of that level (the camera goes to it) and
shows its buttons under it: Info / Select Row / Upgrade More / Upgrade (gold) / Upgrade (elixir).
"Upgrade More" turns them into Remove Wall (-1) / Add Wall (+10) / Add Wall (+1) / Upgrade / Upgrade -
the same five places - and the Upgrade buttons then show the total price of the walls selected. The
game asks "Upgrade Walls - Do you really want to upgrade the selected Walls for 40000 Gold?" - Okay.

The buttons are see-through (the village shows through them), so they are found by their LABELS,
read once per visit ("Upgrade More", "Upgrade"); their prices with the game-font digit reader.

So as many walls of the cheapest level as the gold allows (above the gold kept for searching bases)
go in one batch paid with gold, as many as the elixir allows in one paid with elixir (the fuller one
first); then the next level, until neither pays for one more wall. Before Okay the total on the button
and the amount in the game's question are both checked against what may be spent. Gems never.
"""

import logging
import re
import time

from ..core import vision
from ..core.control import control
from ..core.space import space
from ..states import go_home
from . import loot, panel, upgrades, village

log = logging.getLogger("bot")

MAIN = upgrades.MAIN
LABELS = (250, 700, 1150, 360)         # the selected wall controls: action row and upgrade row
DIALOG_LINE = (680, 494, 560, 44)      # "... Walls for 40000 Gold?" (2nd line of the question, centred)
RESOURCES = ("gold", "elixir")         # walls are never paid with dark elixir (or gems)
MAX_BATCHES = 64                       # safety bound: wall levels × gold/elixir batches per visit
TAP_GAP = 0.18                         # between two "Add Wall" taps (faster ones get lost)


def cfg(bot):
    return bot.settings.get("steps", {}).get("walls") or {}


def _profile_record(bot, account):
    if not isinstance(bot.state, dict):
        return None
    profiles = bot.state.setdefault("wall_progress", {})
    if not isinstance(profiles, dict):
        log.warning("Wall progress state is malformed; recreating the profile records")
        profiles = bot.state["wall_progress"] = {}
    profile_name = str(bot.settings.get("profile") or "default")
    profile_data = profiles.setdefault(profile_name, {"accounts": {}})
    if not isinstance(profile_data, dict):
        log.warning("Wall progress for profile %s is malformed; recreating it", profile_name)
        profile_data = profiles[profile_name] = {"accounts": {}}
    accounts = profile_data.setdefault("accounts", {})
    if not isinstance(accounts, dict):
        log.warning("Wall account progress for profile %s is malformed; recreating it", profile_name)
        accounts = profile_data["accounts"] = {}
    record = accounts.setdefault(account["name"], {"unit_prices": {}})
    if not isinstance(record, dict):
        log.warning("Wall progress for %s on profile %s is malformed; recreating it",
                    account["name"], profile_name)
        record = accounts[account["name"]] = {"unit_prices": {}}
    profile_data["last_account"] = account["name"]
    return profile_name, profile_data, record


def estimate_gold_needed(rows):
    """Return (gold-equivalent cost, wall count), or (None, None) when a wall row is incomplete."""
    gold, count = 0, 0
    for row in rows:
        if row.get("base") != "wall":
            continue
        quantity = row.get("remaining_count")
        if quantity is None:
            quantity = _count(row.get("name"))
        cost = row.get("cost")
        if (not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 0
                or not isinstance(cost, int) or isinstance(cost, bool) or cost <= 0):
            return None, None
        gold += quantity * cost
        count += quantity
    return gold, count


def _remember_unit_price(bot, account, level, price, resource):
    if level is None:
        return
    progress = _profile_record(bot, account)
    if progress is None:
        return
    _profile, _profile_data, record = progress
    prices = record.setdefault("unit_prices", {})
    if not isinstance(prices, dict):
        log.warning("Wall unit-price cache for %s is malformed; recreating it", account["name"])
        prices = record["unit_prices"] = {}
    entry = prices.get(str(level))
    if not isinstance(entry, dict):
        entry = prices[str(level)] = {}
    entry[resource] = price
    entry["updated_at"] = int(time.time())


def _record_estimate(bot, account, amount, count, complete, rows=None):
    progress = _profile_record(bot, account)
    if progress is None:
        return None, None, None
    profile_name, _profile_data, record = progress
    if amount is not None:
        record["gold_needed"] = amount
    if count is not None:
        record["walls_remaining"] = count
    if rows is not None:
        inventory = []
        for row in rows:
            quantity = row.get("remaining_count")
            if quantity is None:
                quantity = _count(row.get("name"))
            if isinstance(quantity, int) and quantity > 0:
                inventory.append({"name": row.get("name"), "count": quantity, "unit_cost": row.get("cost"),
                                  "page": row.get("page", 0)})
        record["wall_inventory"] = inventory
    record["estimate_complete"] = complete
    record["estimated_at"] = int(time.time())
    from .. import config
    config.save_state(bot.state)
    bot.status(wall_gold_needed=record.get("gold_needed"), wall_gold_account=account["name"],
               wall_gold_profile=profile_name, wall_gold_estimate_complete=complete)
    log.info("Walls remaining on %s (%s profile): %s gold for %s wall(s)%s",
             account["name"], profile_name,
             f"{record['gold_needed']:,}" if isinstance(record.get("gold_needed"), int) else "unknown",
             f"{record['walls_remaining']:,}" if isinstance(record.get("walls_remaining"), int) else "unknown",
             "" if complete else " (estimate incomplete)")
    return record.get("gold_needed"), record.get("estimate_complete"), profile_name


def budget(bot, have):
    """What may be spent on walls: the gold above what is kept for searching bases, the elixir above
    what is kept (0 by default)."""
    c = cfg(bot)
    keep = {"gold": int(c.get("keep_gold", upgrades.KEEP_GOLD) or 0), "elixir": int(c.get("keep_elixir", 0) or 0)}
    return {r: max(0, have[r] - keep[r]) if have.get(r) is not None else 0 for r in RESOURCES}


def _count(name):
    """'Wall x 216' -> 216 (walls of that level), None if not read."""
    m = re.search(r"x\s*(\d+)\s*$", name or "", re.I)
    return int(m.group(1)) if m else None


DIGIT_LIKE = str.maketrans("silo|zbg", "51101269")     # what the text reader makes of game-font digits


def _level(title):
    """'Wall (Level 16)' -> 16 (also from 'LeveI s' = 5, 'Leveli6' = 16)."""
    m = re.search(r"leve[l1i|]\W*([0-9silo|zbg]{1,2})", (title or "").lower())
    return int(m.group(1).translate(DIGIT_LIKE)) if m else None


# ----------------------------------------------------------------------------- the panel row
def cheapest_row(bot, money, account, start_page=0, verbose=False):
    """The panel's cheapest wall row that one of the resources can pay (or None). Reads the list
    sorted cheapest first only as far as needed: names only for price-only rows (walls) within
    reach, and it stops at the first wall row, or once prices are past what can be spent."""
    top = max(money.values())
    red = set()

    def want(r):
        return r.get("timeless") and not r["red"] and r["cost"] and r["cost"] <= top

    def stop(rows):
        for r in rows:
            if r.get("base") == "wall" and r["cost"] and r["cost"] <= top:
                return True
            if r["cost"] and r["cost"] > top:
                return True                            # sorted: every later price is higher
            if r["red"] and r["res"] in RESOURCES:
                red.add(r["res"])
        return red >= set(RESOURCES)                   # later rows cost more than both resources have

    data = panel.scan(bot, MAIN, {}, need=(), account=account, stop_when=stop, start_page=start_page, want=want)
    walls = [r for r in data["rows"] if r.get("base") == "wall" and r["cost"] and r["cost"] <= top]
    if verbose:
        candidates = ", ".join(f"{r.get('name') or 'wall'}: {r['cost']:,} {r.get('res') or '?'}"
                               for r in walls) or "none"
        log.info("Wall test: scanned %d row(s) from page %d; sorted=%s complete=%s; affordable wall rows: %s",
                 len(data["rows"]), data.get("first", 0), data.get("sorted", False),
                 data.get("complete", False), candidates)
    return (min(walls, key=lambda r: r["cost"]) if walls else None), data


# ----------------------------------------------------------------------------- the wall buttons
def read_bar(frame):
    """Read the three action and three upgrade controls in normal or multi-select mode."""
    region = space.region(*LABELS)
    found, numbers = [], []
    for b in panel._detect(frame, region):
        text = panel._line(frame, b).strip().lower()
        clean = re.sub(r"[^a-z]", "", text)
        label = (b[0] + b[2] // 2, b[1], text)
        if any(word in clean for word in ("info", "select", "row", "upgr", "grade", "more", "remove", "add")):
            found.append(label)
        elif re.search(r"(?<!\d)10(?!\d)", text):
            numbers.append(label)
    if not found:
        return None

    def columns(labels):
        groups = []
        for cx, y, text in sorted(labels):
            if groups and abs(groups[-1]["x"] - cx) < space.s(45):
                group = groups[-1]
                group["x"] = round((group["x"] * group["n"] + cx) / (group["n"] + 1))
                group["n"] += 1
                group["text"] += " " + text
                group["y"] = min(group["y"], y)
                group["bottom"] = max(group["bottom"], y)
            else:
                groups.append({"x": cx, "y": y, "bottom": y, "text": text, "n": 1})
        return groups

    top_y = min(y for _, y, _ in found)
    top_labels = [(cx, y, text) for cx, y, text in found if y <= top_y + space.s(55)]
    top = columns(top_labels)
    initial_text = [re.sub(r"[^a-z]", "", group["text"]) for group in top]
    if (any("remove" in text for text in initial_text)
            and any("add" in text for text in initial_text)
            and sum("upgr" in text or "grade" in text for text in initial_text) >= 2):
        top_labels.extend((cx, y, text) for cx, y, text in numbers
                          if top_y - space.s(45) <= y <= top_y + space.s(55))
        top = columns(top_labels)
        found.extend(label for label in numbers if label in top_labels)
    top_text = [(group, re.sub(r"[^a-z]", "", group["text"])) for group in top]
    add_groups = [group for group, text in top_text
                  if "add" in text or re.search(r"(?<!\d)10(?!\d)", group["text"])]
    remove_group = next((group for group, text in top_text if "remove" in text), None)
    upgrade_columns = [group for group, text in top_text if "upgr" in text or "grade" in text]
    nearby_numbers = [y for _, y, _ in numbers
                      if top_y - space.s(45) <= y <= top_y + space.s(100)]
    multi = bool(remove_group and add_groups
                 and (len(add_groups) >= 2 or len(upgrade_columns) >= 2 or nearby_numbers))
    more = None
    if multi:
        add_groups.sort(key=lambda group: group["x"])
        if len(add_groups) == 1:
            add1 = add_groups[0]
            add10_x = round((remove_group["x"] + add1["x"]) / 2)
            slots = sorted((remove_group["x"], add10_x, add1["x"]))
        else:
            slots = sorted((remove_group["x"], add_groups[0]["x"], add_groups[-1]["x"]))
        lower = [(cx, y, text) for cx, y, text in found
                 if ("upgr" in text or "grade" in text) and y > top_y + space.s(55)]
        if lower:
            upgrade_columns = columns(lower)
    else:
        slots = sorted(group["x"] for group in top)
        if len(slots) != 3:
            return None
        more = next((group["x"] for group, text in top_text if "more" in text), None)
        lower = [(cx, y, text) for cx, y, text in found
                 if ("upgr" in text or "grade" in text) and "more" not in text
                 and y > top_y + space.s(55)]
        upgrade_columns = columns(lower or [(cx, y, text) for cx, y, text in found
                                             if ("upgr" in text or "grade" in text) and "more" not in text])
    up_y = {group["x"]: group["bottom"] for group in upgrade_columns}
    if len(up_y) < 2:
        return None
    up_tap_y = {x: y - space.s(24) for x, y in up_y.items()}
    centers = slots + list(up_y)
    return {"slots": slots, "texts": [group["text"] for group in columns(found)],
            "label_y": top_y, "y": top_y - space.s(24), "more": more, "multi": multi,
            "ups": sorted(up_y), "up_y": up_y, "up_tap_y": up_tap_y,
            "title": (int(sum(centers) / len(centers)) - space.s(250), top_y - space.s(142),
                      space.s(500), space.s(50))}


def _title(bot, bar):
    text, _ = vision.text_reader.read_line(bot.shot(), bar["title"])
    return text.strip()


def _price(frame, bar, x, expected=None):
    """The price on an Upgrade button (above the hammers, 66 px over its label), read twice - with the
    game-font digit reader and with the text reader (on a smaller screen the digit reader can drop
    digits: "4 000 000" read as 40) - and its resource. Returns ([readings], resource)."""
    box = (x - space.s(65), bar["up_y"].get(x, bar["label_y"]) - space.s(84), space.s(130), space.s(36))
    reads = []
    v = vision.digits.read(frame, box)
    if v and v >= 1000:
        reads.append(v)

    def read_text(width):
        text, confidence = vision.text_reader.read_line(frame, (box[0], box[1], space.s(width), box[3]))
        digits = re.sub(r"\D", "", text.translate(DIGIT_LIKE) if re.search(r"\d", text) else "")
        if digits and confidence > 0.6:
            value = int(digits)
            if value >= 1000:
                reads.append(value)

    read_text(104)                                  # stop before the resource coin
    if expected and expected not in reads:
        read_text(100)                              # alternate crop for clipped first/last digits
    return reads, _resource(frame, box)


def _vote(*readings):
    """One price from several readings: the one most of them agree on; when they all differ, the
    highest (a price read too low would select more walls than the storage pays for)."""
    vals = [v for v in readings if v and v >= 1000]
    if not vals:
        return None
    best = max(vals, key=lambda v: (vals.count(v), v))
    return best


def _blue(frame, bar, x):
    """The blue Upgrade button pays with Wall Rings (a magic item): never used."""
    import cv2
    ly = bar["up_y"].get(x, bar["label_y"])
    patch = frame[max(0, ly - space.s(50)):ly - space.s(5), max(0, x - space.s(45)):x + space.s(45)]
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(int)
    return float(((hsv[:, 0] >= 95) & (hsv[:, 0] <= 125) & (hsv[:, 1] > 110) & (hsv[:, 2] > 110)).mean()) > 0.12


def _resource(frame, box):
    """Gold coin or elixir drop next to a price on a wall button."""
    import cv2
    x, y, w, h = [int(v) for v in box]
    patch = frame[max(0, y):y + h, max(0, x):x + w]
    if patch.size == 0:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(int)
    hue, sat, val = hsv[:, 0], hsv[:, 1], hsv[:, 2]
    gold = ((hue >= 18) & (hue <= 35) & (sat > 150) & (val > 170)).sum()
    elixir = ((hue >= 125) & (hue <= 170) & (sat > 80) & (val > 80)).sum()
    if max(gold, elixir) < 25 or min(gold, elixir) > max(gold, elixir) * 0.6:
        return None                                       # unclear (the village shows through)
    return "gold" if gold > elixir else "elixir"


def _upgrade_buttons(frame, bar):
    """{resource: x} of the resource Upgrade buttons: the blue one (Wall Rings) is left out; of the
    others the left one is gold and the right one elixir (one alone: by the colour of its price)."""
    ups = sorted(x for x in bar["ups"] if not _blue(frame, bar, x))
    if len(ups) >= 2:
        return {"gold": ups[0], "elixir": ups[1]}
    out = {}
    for x in ups:
        res = _price(frame, bar, x)[1]
        if res:
            out[res] = x
    return out


def _count_in(title):
    """How many walls are selected: 'Wall (Level 16)x 6' -> 6 (also "x'l", 'x l' = 1), None if not read."""
    low = (title or "").lower()
    m = re.search(r"leve[l1i|]\W*[0-9silo|zbg]{1,2}", low)
    m = re.search(r"[x×]\s*\W?\s*([0-9li|]{1,3})", low[m.end():] if m else low)
    return int(m.group(1).translate(DIGIT_LIKE)) if m else None


def _price_count(readings, per):
    counts = {value // per for value in readings if value >= per and value % per == 0}
    return counts.pop() if len(counts) == 1 else None


def _selected(bot, bar, tries=3, per=None, res=None):
    count = None
    for _ in range(tries):
        count = _count_in(_title(bot, bar))
        if count:
            break
        bot.sleep(0.4)
    price_count = None
    if per and res:
        frame = bot.shot()
        x = _upgrade_buttons(frame, bar).get(res)
        if x is not None:
            readings, _ = _price(frame, bar, x, expected=per)
            price_count = _price_count(readings, per)
    if count and price_count and count != price_count:
        log.warning("Walls: title count %d disagrees with the %s button price count %d",
                    count, res, price_count)
        return 0
    return count or price_count


def _select_wall_controls(bot, row, account, bars):
    """Tap the wall row and retry once if its wall-specific controls do not appear."""
    title = ""
    for attempt in range(2):
        log.info("Walls: tapping builder-list row %s (%s each), attempt %d/2",
                 row.get("name") or "wall", f"{row['cost']:,}", attempt + 1)
        if not panel.goto_row(bot, MAIN, row, account=account):
            title = ""
        else:
            bot.sleep(1.2)
            for _ in range(3):
                bar = read_bar(bot.shot())
                if bar and len(bar["slots"]) == 3 and (bar.get("more") is not None or bar.get("multi")):
                    title = _title(bot, bar)
                    if "wall" in title.lower().replace(" ", ""):
                        bars["normal"] = bar
                        log.debug("Wall buttons at %s (labels: %s), title '%s'",
                                  bar["slots"], ", ".join(bar["texts"]), title)
                        return bar, title
                bot.sleep(0.8)
        if attempt == 0:
            log.warning("Walls: wall row was not confirmed selected; retrying the row tap")
            bars.clear()
    return None, title


def _okay(bot, res, total, money, verbose=False):
    """The game's "Upgrade Walls ... for 40000 Gold?" is open: Okay only if it names this resource and an
    amount within what may be spent (normally exactly the expected total). True if the walls were paid."""
    if not bot.wait("wall/dialog_title", 4, interval=0.2):
        log.info("Walls: the 'Upgrade Walls' question did not come")
        bot.save_error("walls-no-question")
        village._close_offer(bot)                      # whatever came instead: closed, never accepted
        return False
    text, _ = vision.text_reader.read_line(bot.frame, space.region(*DIALOG_LINE))
    low = text.lower().replace(" ", "")
    m = re.search(r"for([\d,.]+)([a-z]+)", low)
    asked = int(re.sub(r"\D", "", m.group(1)) or 0) if m else None
    named = m and ("gold" if m.group(2).startswith("gol") else "elixir" if m.group(2).startswith("eli") else None)
    if verbose:
        log.info("Wall test: confirmation OCR=%r; parsed=%s %s; expected=%s %s; spend limit=%s %s",
                 text.strip(), f"{asked:,}" if asked else "unreadable", named or "unreadable",
                 f"{total:,}", res, f"{money:,}", res)
    if not m or named != res or not asked or asked != total or asked > money:
        log.warning("Walls: confirmation mismatch (asks '%s', expected %s %s, limit %s %s); cancelled",
                    text.strip(), f"{total:,}", res, f"{money:,}", res)
        bot.save_error("walls-confirmation-mismatch")
        bot.tap_point("dialog.cancel")
        bot.sleep(0.6)
        return False
    bot.tap_point("dialog.okay")
    bot.sleep(1.2)
    if vision.find(bot.shot(), "wall/dialog_title"):
        bot.tap_point("dialog.cancel")                 # did not take: never leave it open
        bot.sleep(0.6)
        return False
    if not vision.find(bot.frame, "build/close"):      # something else popped up (never a gem offer: close it)
        log.info("Walls: something else came up after Okay (kept as walls-after-okay)")
        bot.save_error("walls-after-okay")
        village._close_offer(bot)
        return False
    return True


def batch(bot, row, res, want, money, bars, account, verbose=False):
    """Select `want` walls of the row's level and pay them with `res` (at most `money`). The panel
    must be open with the row's page on screen (or it is found again). bars: the button places read
    this visit (filled on the first batch). Returns how many were upgraded.
    The number selected is read from the title ('Wall (Level 16)x 6'), the price of one wall from the
    list and the button (it must agree), so a misread price never selects more than the storage pays."""
    bar, title = _select_wall_controls(bot, row, account, bars)
    if not bar or len(bar["slots"]) != 3 or (bar.get("more") is None and not bar.get("multi")):
        log.info("Walls: no 'Upgrade More' under the selected wall (labels: %s)",
                 ", ".join(bar["texts"]) if bar else "none")
        bot.save_error("walls-no-buttons")
        return 0
    if "wall" not in title.lower().replace(" ", ""):
        log.warning("Walls: '%s' was selected, not a wall: nothing done", title)
        bot.save_error("walls-not-a-wall")
        return 0
    level = _level(title)
    if verbose:
        log.info("Wall test: selected %s; button labels=%s; row price=%s %s",
                 title, ", ".join(bar["texts"]), f"{row['cost']:,}", res)
    activated = not bar.get("multi")
    if activated:
        bot.tap(bar["more"], bar["y"], jitter=2)
        end = time.monotonic() + 3
        while time.monotonic() < end:
            bot.sleep(0.4)
            changed = read_bar(bot.shot())
            if changed and changed.get("multi"):
                bar = changed
                title = _title(bot, bar)
                break
        else:
            log.info("Walls (level %s): Upgrade More did not activate", level or "?")
            bot.save_error("walls-no-multi")
            return 0
    elif verbose:
        log.info("Wall test: selected-wall controls are already in multi-select mode; not toggling again")
    slots = sorted(bar["slots"])
    i = slots.index(bar["more"]) if bar.get("more") is not None else len(slots) - 1
    add1, add10 = slots[i], slots[i - 1] if i >= 1 else None
    remove = slots[i - 2] if i >= 2 else None
    frame = bot.shot()
    ups = _upgrade_buttons(frame, bar)
    if res not in ups:
        log.info("Walls (level %s): no Upgrade button priced in %s", level or "?", res)
        return 0
    x = ups[res]
    reads, seen = _price(frame, bar, x, expected=row.get("cost"))
    if verbose:
        log.info("Wall test: %s button price readings=%s; detected resource=%s",
                 res, ", ".join(f"{r:,}" for r in reads) or "none", seen or "unclear")
    if seen and seen != res:
        log.info("Walls (level %s): the %s button looks like %s - not upgrading", level or "?", res, seen)
        return 0
    if not reads:
        log.info("Walls (level %s): the %s button price could not be read", level or "?", res)
        bot.save_error("walls-no-price")
        return 0
    row_price = row["cost"]
    per = (row_price if row_price and _price_count(reads, row_price) is not None
           else _vote(row_price, *reads))
    if not per:
        log.info("Walls (level %s): the price of one wall could not be read", level or "?")
        bot.save_error("walls-no-price")
        return 0
    if per != row["cost"] or any(r != per for r in reads):
        log.info("Walls (level %s): one wall costs %s (list %s, button read %s)", level or "?", f"{per:,}",
                 f"{row['cost']:,}", ", ".join(f"{r:,}" for r in reads) or "-")
    row["cost"] = per
    want = min(want, money // per)
    if want < 1:
        return 0
    selected = _selected(bot, bar, per=per, res=res)
    if selected is None and activated:
        selected = _price_count(reads, per) or 1
    available = _count(row.get("name"))
    if not selected or available is None or selected > available:
        log.info("Walls (level %s): selected wall count is unreadable or exceeds the available count",
                 level or "?")
        bot.save_error("walls-count")
        return 0
    delta = want - selected
    tens, ones = divmod(max(0, delta), 10)
    if verbose:
        log.info("Wall test: selecting %d wall(s) at %s each (%s total limit); Add +10 taps=%d, +1 taps=%d",
                 want, f"{per:,}", f"{money:,}", tens, ones)
    if tens and add10 is not None:
        bot.tap(add10, bar["y"], jitter=2, times=tens, interval=TAP_GAP)
    elif tens:
        ones += 10 * tens
    if ones or delta < 0:
        target_button = add1 if delta >= 0 else remove
        if target_button is None:
            log.info("Walls (level %s): cannot safely adjust the selected wall count", level or "?")
            bot.save_error("walls-count")
            return 0
        bot.tap(target_button, bar["y"], jitter=2, times=ones if delta >= 0 else -delta,
                interval=TAP_GAP)
    got, last = None, None
    for _ in range(5):
        bot.sleep(0.5)
        got = _selected(bot, bar, tries=1, per=per, res=res)
        if got == want or (got and got == last):
            break
        last = got
    if got is None and delta == 0:
        got = selected
    if not got or got > want or got * per > money:
        log.info("Walls (level %s): %s selected, %d wanted (%s %s may be spent) - not upgrading", level or "?",
                 got if got else "? walls", want, f"{money:,}", res)
        bot.save_error("walls-count")
        return 0
    total = got * per
    log.info("Walls (level %s): upgrading %d for %s %s (%s each)", level or "?", got, f"{total:,}", res, f"{per:,}")
    if verbose:
        log.info("Wall test: confirmed selection count=%d; sending the %s Upgrade button tap", got, res)
    bot.tap(x, bar.get("up_tap_y", {}).get(x, bar["y"]), jitter=2)
    if not _okay(bot, res, total, money, verbose=verbose):
        return 0
    _remember_unit_price(bot, account, level, per, res)
    panel.AT["page"] = None
    return got


# ----------------------------------------------------------------------------- one visit
def run(bot, account, max_batches=MAX_BATCHES, allow_protected=False, verbose=False):
    """Put the account's gold and elixir (above what is kept) into walls, the cheapest level first,
    many walls per batch. Walls do not need a free builder. verbose emits test diagnostics at INFO.
    Returns the number of walls upgraded."""
    if not go_home(bot):
        return 0
    if upgrades.refuse(bot, account, "wall upgrades", allow_protected=allow_protected):
        return 0
    have = loot.home_resources(bot)
    money = budget(bot, have)
    if have.get("gold") is None and have.get("elixir") is None:
        log.info("%s: could not read the resources - purchasing is disabled", account["name"])
    log.info("%s: walls with up to %s gold and %s elixir (has %s gold, %s elixir)", account["name"],
             f"{money['gold']:,}", f"{money['elixir']:,}", f"{have.get('gold') or 0:,}", f"{have.get('elixir') or 0:,}")
    if verbose:
        log.info("Wall test: account=%s; keep gold=%s, keep elixir=%s; maximum batches=%d",
                 account["name"], f"{have.get('gold') - money['gold']:,}" if have.get("gold") is not None
                 else "unknown", f"{have.get('elixir') - money['elixir']:,}" if have.get("elixir") is not None
                 else "unknown", max_batches)
    t0 = time.monotonic()
    data = panel.scan(bot, MAIN, {}, need=(), full=True, account=account, max_pages=32,
                      want=lambda _row: True, include_red_costs=True)
    wall_rows = [row for row in data["rows"] if row.get("base") == "wall"]
    wall_rows.sort(key=lambda row: (row["cost"] if isinstance(row.get("cost"), int) else float("inf"),
                                    row.get("page", 0)))
    for row in wall_rows:
        row["remaining_count"] = _count(row.get("name"))
    scanned_amount, scanned_count = estimate_gold_needed(wall_rows)
    scan_complete = bool(data.get("complete")) and scanned_amount is not None
    _record_estimate(bot, account, scanned_amount if scan_complete else None,
                     scanned_count if scan_complete else None, scan_complete, wall_rows)
    if verbose:
        log.info("Wall test: inventory scan found %d wall row(s), %s; complete=%s",
                 len(wall_rows), f"{scanned_count} wall(s), {scanned_amount:,} gold-equivalent"
                 if scan_complete else "estimate unavailable", scan_complete)

    pages = bot.state.setdefault("wall_page", {}) if isinstance(bot.state, dict) else {}
    done, spent, bars, attempts = 0, {r: 0 for r in RESOURCES}, {}, 0
    if not data.get("sorted"):
        log.warning("Walls: builder list is not confirmed sorted; processing only rows from the inventory scan")
    if not data.get("complete"):
        log.warning("Walls: inventory scan did not reach the end; purchase and estimate may be incomplete")
    for row in wall_rows:
        control.checkpoint()
        if row.get("red"):
            continue
        left = row.get("remaining_count")
        if not isinstance(left, int) or isinstance(left, bool) or left <= 0:
            log.warning("Walls: skipping row with unreadable wall quantity: %s", row.get("name"))
            continue
        if not isinstance(row.get("cost"), int) or row["cost"] <= 0:
            log.warning("Walls: skipping unreadable wall price for %s (page %s, resource %s, red=%s)",
                        row.get("name"), row.get("page", "?"), row.get("res"), row.get("red"))
            continue
        if verbose:
            log.info("Wall test: considering %s, %d available at %s each",
                     row["name"], left, f"{row['cost']:,}")
        pages[account["name"]] = row.get("page", 0)
        for res in ("elixir", "gold"):
            while left > 0 and money[res] >= row["cost"] and attempts < max_batches:
                control.checkpoint()
                want = min(left, money[res] // row["cost"])
                if want <= 0:
                    break
                attempts += 1
                n = batch(bot, row, res, want, money[res], bars, account, verbose=verbose)
                if not n:
                    bars.clear()
                    village.close_menu(bot, MAIN["safe"])
                    go_home(bot, 15)
                    break
                unit_cost = row["cost"]
                left -= n
                row["remaining_count"] = left
                row["name"] = f"Wall x {left}"
                done += n
                money[res] -= n * unit_cost
                spent[res] += n * unit_cost
                bot.stats["walls"] = bot.stats.get("walls", 0) + n
                amount, count = estimate_gold_needed(wall_rows)
                complete = bool(data.get("complete")) and amount is not None
                _record_estimate(bot, account, amount if complete else None, count if complete else None,
                                 complete, wall_rows)
                if verbose:
                    log.info("Wall test: confirmed %d purchase(s); %s budget now %s; estimate %s",
                             n, res, f"{money[res]:,}",
                             f"{amount:,} gold for {count} wall(s)" if complete else "incomplete")
                if left <= 0:
                    break
            if attempts >= max_batches:
                log.warning("Walls: stopped at the %d-batch safety limit", max_batches)
                break
        if attempts >= max_batches:
            break
    village.close_menu(bot, MAIN["safe"])
    go_home(bot)
    if isinstance(bot.state, dict):
        from .. import config
        config.save_state(bot.state)
    after = loot.home_resources(bot)
    log.info("%s: %d wall(s) upgraded in %.0f s%s - gold %s, elixir %s left", account["name"], done,
             time.monotonic() - t0, f" ({', '.join(f'{v:,} {r}' for r, v in spent.items() if v)})" if done else "",
             f"{after['gold']:,}" if after.get("gold") is not None else "?",
             f"{after['elixir']:,}" if after.get("elixir") is not None else "?")
    return done
