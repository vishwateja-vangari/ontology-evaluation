"""Deterministic synthetic data for the 24-store promotion."""

from datetime import date, timedelta
from random import Random


DISTRICTS = ("North District", "South District")


CLOSE = date(2025, 11, 30)


LAST_WEEK_START = date(2025, 11, 24)


CHECKPOINT = date(2025, 11, 23)


ONE_DAY = timedelta(days=1)


ONE_WEEK = timedelta(days=7)


def amounts(total_cents, count, variation, rng):
    """Distribute an exact amount across varied transactions in whole cents."""
    average, remainder = divmod(total_cents, count)
    values = [average + (i < remainder) for i in range(count)]
    for i in range(0, count - 1, 2):
        offset = rng.randint(-variation, variation)
        values[i] += offset
        values[i + 1] -= offset
    rng.shuffle(values)
    return values


def seeded_ledger():
    rng = Random(20251207)
    stores, sales, refunds = [], [], []
    profiles = (
        (102_000_000, 10_800_000, 5_200_000, 650, 7_800_000, 975),
        (96_500_000, 10_500_000, 4_500_000, 600, 1_400_000, 200),
    )
    for index, (district, profile) in enumerate(zip(DISTRICTS, profiles)):
        gross, discount, nov_cents, nov_count, dec_cents, dec_count = profile
        keys = list(range(101 + index * 100, 113 + index * 100))
        stores.extend({"shop_key": key, "label": f"Store {key}", "district": district} for key in keys)

        def sale_lines(count, total, discounts, month, promo="WK25", state="P"):
            lines = []
            cents = amounts(total, count, 6_000, rng)
            adjustments = amounts(discounts, count, 450, rng)
            for line_index, (price, applied) in enumerate(zip(cents, adjustments)):
                day = date(2025, month, rng.randint(15, 30) if month == 11 else rng.randint(1, 28))
                sale = {"line_key": len(sales) + 1, "shop_key": keys[line_index % len(keys)],
                        "promo_key": promo, "biz_day": day, "state": state,
                        "ext_cents": price, "adj_cents": applied}
                sales.append(sale)
                lines.append(sale)
            return lines

        def add_refunds(lines, total, month, status="C", *, partial=True, cutoff=7):
            assigned = amounts(total, len(lines), 1_000, rng)
            for row_index, (line, amount) in enumerate(zip(lines, assigned)):
                if amount > line["ext_cents"] - line["adj_cents"]:
                    raise ValueError("Refund exceeds the original paid amount")
                pieces = [amount // 2, amount - amount // 2] if partial and row_index % 4 == 0 else [amount]
                for piece in pieces:
                    if month == 11:
                        day = rng.randint(line["biz_day"].day, 30)
                    else:
                        day = rng.randint(1, cutoff) if cutoff == 7 else cutoff
                    refunds.append({"event_key": len(refunds) + 1, "line_key": line["line_key"],
                                    "post_day": date(2025, month, day), "code": status,
                                    "amount_cents": piece})

        cohort = sale_lines(6_000, gross, discount, 11)
        eligible = [line for line in cohort if line["ext_cents"] - line["adj_cents"] >= 12_000]
        rng.shuffle(eligible)
        add_refunds(eligible[:nov_count], nov_cents, 11)
        add_refunds(eligible[nov_count:nov_count + dec_count], dec_cents, 12)
        extra = eligible[nov_count + dec_count:]
        add_refunds(extra[:40], 280_000, 12, partial=False, cutoff=8)
        add_refunds(extra[40:80], 260_000, 12, "O", partial=False)
        add_refunds(extra[80:120], 260_000, 12, "V", partial=False)

        october = sale_lines(500, 10_500_000, 600_000, 10)
        add_refunds(october[:300], 2_450_000, 12)
        sale_lines(32, 600_000, 50_000, 11, state="X")
        other_promo = sale_lines(96, 2_100_000, 150_000, 11, promo="WK25B")
        add_refunds(other_promo[:20], 140_000, 12, partial=False)
        sale_lines(80, 1_600_000, 105_000, 11, promo=None)
        sale_lines(48, 960_000, 64_000, 12)

    return {"shops": stores, "promo": [{"promo_key": "WK25", "label": "Winter Kickoff"},
                                        {"promo_key": "WK25B", "label": "Winter Preview"}],
            "pos_line": sales, "rtn_evt": refunds}


def fixture_rows():
    """Rebase the seeded ledger so the published fixture ends in November."""
    tables = seeded_ledger()
    rows = []
    for row in tables["pos_line"]:
        original = row["biz_day"]
        if original <= CLOSE:
            day = original - ONE_WEEK if original.month == CLOSE.month else original
            rows.append({**row, "biz_day": day})
    tables["pos_line"] = rows

    events = []
    for row in tables["rtn_evt"]:
        original = row["post_day"]
        if original <= CLOSE + ONE_WEEK:
            events.append({**row, "post_day": original - ONE_WEEK})
    tables["rtn_evt"] = events
    return tables
