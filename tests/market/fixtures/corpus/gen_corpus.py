"""Reproducible fixture corpus for the local source (SPEC-002 §3/§2.6).

The corpus is synthetic: invented ledgers, invented brand tokens (see
``audit/brand-lexicon.json``) and short stub bodies.  It reproduces the
*shape and ratios* of the SPEC-002 §2.6 baseline — a local corpus whose
build filters to ``excluded={brand:70,broken:12,dupe:17}`` — at the exact
acceptance counts, with roughly 25× less text than the reference instance.

Baseline totals (experts.csv data rows = 452, teams.csv = 32,
featuredScenes.csv = 1):

- brand 70   = 45 expert name-token + 9 expert zone-category
               (07-AuroraZone) + 3 cross-rule core twins (name AND broken
               AND dupe — audit membership follows rule priority) +
               10 teams (5 name-token + 2 member-name + 3 zone-category)
- broken 12  = 11 rows whose promptFile is absent on disk + 1 empty ref
- dupe 17    = 15 exact (id, promptFile) duplicates merged (5 same-ledger
               + 5 cross-ledger pairs + the migraq-style 3-row cluster
               contributing 2 + 3 cross-rule core survivors counted once
               at index merge) + 1 AiShifu-style alias retire +
               1 retired twin pair
- kept 365   = 338 expert rows + 26 team rows + 1 scene row surviving the
               three filters; 338 experts after dedupe merge into 329
               kept drafts + the 3 core survivors + ... (see audit
               ground-truth for the asserted numbers)

Run:  ``python tests/market/fixtures/corpus/gen_corpus.py``
Commit the regenerated CSVs and audit/ground-truth.json with this script.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

CORPUS = Path(__file__).resolve().parent

LEDGERS = [
    "rivercity-ledger",
    "nimbus-ledger",
    "harborlink-ledger",
    "northgate-ledger",
    "lakeside-ledger",
]
CLEAN_CATEGORIES = [
    "01-Product",
    "02-Engineering",
    "03-Design",
    "05-Growth",
    "06-Research",
    "08-Support",
    "09-Finance",
    "10-Operations",
    "11-Legal",
    "12-Education",
    "13-Sales",
]
BRAND_NAME_TOKENS = ["aurora", "nimbus", "rivercity", "harborlink"]
ZONE_CATEGORY = "07-AuroraZone"

EXPERT_COLUMNS = [
    "source",
    "id",
    "expertType",
    "plugin",
    "displayName_zh",
    "displayName_en",
    "profession_zh",
    "profession_en",
    "category",
    "desc_zh",
    "desc_en",
    "author_zh",
    "author_en",
    "visibility",
    "isOPC",
    "createdAt",
    "updatedAt",
    "promptFile",
    "avatar",
    "tags_zh",
    "tags_en",
    "quickPrompts_zh",
    "defaultInitPrompt_zh",
    "memberCount",
    "members",
]


class _Numbering:
    """Deterministic display-field counter (dates, text, categories)."""

    def __init__(self) -> None:
        self._n = 0

    def block(self, count: int) -> list[int]:
        out = [self._n + i + 1 for i in range(count)]
        self._n += count
        return out


def _words(index: int, count: int = 10) -> str:
    base = [
        "the quick brown fox jumps over a lazy dog while reading notes",
        "a modest plan beats a perfect one executed never at all",
        "measure twice cut once then write down what you measured",
        "ship small iterate fast keep the feedback loop short",
        "numbers tell stories when the story starts with numbers",
    ]
    return " ".join(base[(index + offset) % len(base)] for offset in range(count))


def _row(
    *,
    n: int,
    ledger: str,
    ident: str,
    name_zh: str,
    name_en: str,
    category: str,
    prompt: str,
    plugin: str,
    expert_type: str = "agent",
    visibility: str = "public",
    is_opc: str = "false",
    members: str = "",
    member_count: str = "",
    desc_zh: str = "",
    desc_en: str = "",
    extra_cols: dict[str, str] | None = None,
    seen_ids: set[str] | None = None,
) -> dict[str, str]:
    if seen_ids is not None:
        assert ident not in seen_ids, f"corpus id repeated: {ident}"
        seen_ids.add(ident)
    created = f"2026-{(n % 12) + 1:02d}-{(n % 27) + 1:02d}T08:00:00Z"
    updated = f"2026-{(n % 12) + 1:02d}-{(n % 27) + 1:02d}T09:30:00Z"
    row = {
        "source": ledger,
        "id": ident,
        "expertType": expert_type,
        "plugin": plugin,
        "displayName_zh": name_zh,
        "displayName_en": name_en,
        "profession_zh": f"职业{n}号",
        "profession_en": f"Profession {n}",
        "category": category,
        "desc_zh": desc_zh or f"负责{n}号场景的常规任务，输出可核对的结果。",
        "desc_en": desc_en or _words(n),
        "author_zh": f"作者{n}",
        "author_en": f"author-{n}",
        "visibility": visibility,
        "isOPC": is_opc,
        "createdAt": created,
        "updatedAt": updated,
        "promptFile": prompt,
        "avatar": f"avatars/avatar-{n}.png",
        "tags_zh": f"标签{n % 20}",
        "tags_en": f"tag-{n % 20}",
        "quickPrompts_zh": f"帮我看看{n}||再来一条{n}",
        "defaultInitPrompt_zh": f"初始化{n}",
        "memberCount": member_count,
        "members": members,
    }
    if extra_cols:
        row.update(extra_cols)
    return row


# ---------------------------------------------------------------------------
# experts.csv
# ---------------------------------------------------------------------------


def build_expert_rows() -> tuple[list[dict[str, str]], dict[str, list[str]]]:
    rows: list[dict[str, str]] = []
    num = _Numbering()
    # ids never repeat inside the corpus: SPEC-002 §2.6 dedupes on
    # (id, promptFile), so a repeated id would be an unintended dupe.
    # Every merge this fixture exercises is designed, not accidental.
    # The only sanctioned repeats are the collision pairs below, which
    # register the id explicitly before building the row.
    seen: set[str] = set()

    def row(**kw) -> dict[str, str]:
        explicit = kw.pop("seen_ids", None)
        return _row(seen_ids=explicit if explicit is not None else seen, **kw)

    ground: dict[str, list[str]] = {
        "brand_name": [],
        "brand_zone": [],
        "broken": [],
        "dupe_exact": [],
        "dupe_cluster": [],
        "alias_retired": [],
        "mention_only": [],
        "core_samples": [],
        "collision_ids": [],
        "dupe_survivors": [],
        "unknown_col_ids": [],
        "alias_survivor_ids": [],
    }

    # -- 335 clean kept experts (core-00..19 double as the core sample) --
    for n in num.block(322):
        ident = f"core-{n - 1:02d}" if n <= 20 else f"clean-{n - 20:03d}"
        if ident.startswith("core-"):
            ground["core_samples"].append(f"expert.{ident}")
        rows.append(
            row(
                n=n,
                ledger=LEDGERS[n % len(LEDGERS)],
                ident=ident,
                name_zh=f"通用专家{n:03d}",
                name_en=f"General Expert {n:03d}",
                category=CLEAN_CATEGORIES[n % len(CLEAN_CATEGORIES)],
                prompt=f"plugins/general{n % 40:02d}/agents/{ident}.md",
                plugin=f"general{n % 40:02d}",
            )
        )
        if n % 23 == 0:
            rows[-1]["visibility"] = "private"
        if n % 29 == 0:
            rows[-1]["isOPC"] = "true"

    # -- 4 body-only brand mentions: KEPT, extra.brand_mention=true ------
    #    ids follow the global numbering (clean-021..), so no row id ever
    #    repeats within this corpus — every same-id merge below is explicit.
    for n in num.block(4):
        ident = f"mention-{n:03d}"
        rows.append(
            row(
                n=n,
                ledger=LEDGERS[n % len(LEDGERS)],
                ident=ident,
                name_zh=f"晨光协作专家{n}",
                name_en=f"Daylight Sync Expert {n}",
                category="08-Support",
                prompt=f"plugins/general13/agents/{ident}.md",
                plugin="general13",
                desc_zh="对接晨光协作平台，把结果同步到云桥会议系统，并给出摘要。",
                desc_en=(
                    "Coordinates through the Aurora workspace and mirrors "
                    "summaries into Nimbus meetings for the team."
                ),
            )
        )
        ground["mention_only"].append(f"expert.{ident}")

    # -- 6 same-ledger exact (id, promptFile) pairs → clause 1, 6 merged -
    #    These pairs sit in the clean-50x band so their ledger-local numbers
    #    never collide with the core-XX ids used by the blocks below.
    first: dict[str, str]
    for pair in range(6):
        (n,) = num.block(1)
        ident = f"clean-50{pair + 1}"
        prompt = f"plugins/dupe/agents/{ident}.md"
        first = row(
            n=n,
            ledger="rivercity-ledger",
            ident=ident,
            name_zh=f"同账重名{pair + 1:02d}",
            name_en=f"Same Ledger Duplicate {pair + 1:02d}",
            category="02-Engineering",
            prompt=prompt,
            plugin="dupe-pack",
        )
        rows.extend([first, dict(first)])
        ground["dupe_exact"].append(f"expert.{ident}")

    # -- 5 cross-ledger pairs (unknown column on the loser) → 5 merged ---
    for pair in range(5):
        (n,) = num.block(1)
        ident = f"clean-51{pair + 1}"
        prompt = f"plugins/dupe/agents/{ident}.md"
        first = row(
            n=n,
            ledger="rivercity-ledger",
            ident=ident,
            name_zh=f"重名专家{ident}",
            name_en=f"Duplicate Expert {ident}",
            category="02-Engineering",
            prompt=prompt,
            plugin="dupe-pack",
        )
        second = dict(first)
        second["source"] = "nimbus-ledger"
        second["unknownColumn"] = "value-x"
        rows.extend([first, second])
        ground["dupe_exact"].append(f"expert.{ident}")
        ground["unknown_col_ids"].append(f"expert.{ident}")

    # -- migraq-style cluster: 3 identical rows → keep 1, merged 2 --------
    (n1, n2, n3) = num.block(3)
    cluster_prompt = "plugins/cluster/agents/migraq-cluster.md"
    cluster = row(
        n=n1,
        ledger="rivercity-ledger",
        ident="MigraqCluster",
        name_zh="迁移集群专家",
        name_en="Migraq Cluster Expert",
        category="10-Operations",
        prompt=cluster_prompt,
        plugin="cluster-pack",
    )
    member1 = dict(cluster)
    member1["source"] = "nimbus-ledger"
    member2 = dict(cluster)
    member2["source"] = "harborlink-ledger"
    rows.extend([cluster, member1, member2])
    ground["dupe_cluster"].append("expert.migraqcluster")
    ground["dupe_survivors"].append("expert.migraqcluster")

    # -- AiShifu-style alias merge (retire the old edition) ---------------
    (n4, n5) = num.block(2)
    alias_prompt = "plugins/legacy/agents/aishi-lineage.md"
    retired = row(
        n=n4,
        ledger="rivercity-ledger",
        ident="AishiLegacy",
        name_zh="旧版诗赋专家",
        name_en="Aishi Legacy Expert",
        category="12-Education",
        prompt=alias_prompt,
        plugin="legacy-pack",
    )
    survivor = row(
        n=n5,
        ledger="nimbus-ledger",
        ident="AishiFu",
        name_zh="诗赋专家",
        name_en="Aishi Fu Expert",
        category="12-Education",
        prompt=alias_prompt,
        plugin="legacy-pack",
        # The retired row names its survivor (SPEC-007 §4 alias rule: the old
        # edition's id survives inside the new one's extra.alias).
        extra_cols={"alias_of": "AishiLegacy"},
    )
    retired = dict(survivor)
    retired["source"] = "rivercity-ledger"
    retired["id"] = "AishiLegacy"
    retired["displayName_zh"] = "旧版诗赋专家"
    retired["displayName_en"] = "Aishi Legacy Expert"
    retired.pop("alias_of", None)
    rows.extend([retired, survivor])
    ground["alias_retired"].append("expert.aishilegacy")
    ground["alias_survivor_ids"].append("expert.aishifu")

    # -- 12 L-BROKEN: 11 rows with a dangling promptFile + 1 empty -------
    for offset, n in enumerate(num.block(11), start=1):
        ident = f"broken-{offset:02d}"
        rows.append(
            row(
                n=n,
                ledger=LEDGERS[n % len(LEDGERS)],
                ident=ident,
                name_zh=f"失效专家{offset:02d}",
                name_en=f"Missing Body Expert {offset:02d}",
                category=CLEAN_CATEGORIES[n % len(CLEAN_CATEGORIES)],
                prompt=f"plugins/gone/agents/{ident}.md",
                plugin="broken-pack",
            )
        )
        ground["broken"].append(f"expert.{ident}")
    (n_empty,) = num.block(1)
    rows.append(
        row(
            n=n_empty,
            ledger="northgate-ledger",
            ident="broken-empty",
            name_zh="无正文专家",
            name_en="Bodyless Expert",
            category="06-Research",
            prompt="",
            plugin="broken-pack",
        )
    )
    ground["broken"].append("expert.broken-empty")

    # -- 9 L-BRAND zone-category exclusions -------------------------------
    for offset, n in enumerate(num.block(9), start=1):
        ident = f"brand-zone-{offset:02d}"
        rows.append(
            row(
                n=n,
                ledger=LEDGERS[n % len(LEDGERS)],
                ident=ident,
                name_zh=f"区域专家{offset:02d}",
                name_en=f"Zone Expert {offset:02d}",
                category=ZONE_CATEGORY,
                prompt=f"plugins/zone/agents/{ident}.md",
                plugin="zone-pack",
            )
        )
        ground["brand_zone"].append(f"expert.{ident}")

    # -- 45 plain L-BRAND name-token exclusions ---------------------------
    for offset, n in enumerate(num.block(48), start=1):
        ident = f"brand-{offset:02d}"
        token = BRAND_NAME_TOKENS[(offset - 1) % len(BRAND_NAME_TOKENS)]
        rows.append(
            row(
                n=n,
                ledger=LEDGERS[n % len(LEDGERS)],
                ident=ident,
                name_zh=f"{token}官方合作专家{n}",
                name_en=f"{token.capitalize()} Official Expert {n}",
                category=CLEAN_CATEGORIES[n % len(CLEAN_CATEGORIES)],
                prompt=f"plugins/brand/agents/{ident}.md",
                plugin="brand-pack",
            )
        )
        ground["brand_name"].append(f"expert.{ident}")

    # -- 3 same-id/different-prompt collision pairs (SPEC-002 §2.6 "同 id 双
    #    账本冗余"): both rows are clean, so the row-level (id, promptFile)
    #    key keeps each of them; they fold at build time into one listing —
    #    the survivor records the loser's ledger in extra.dedupe_of and unions
    #    both ledgers under source.extra.ledgers (SPEC-007 §4 "source 合并").
    #    ids live in the clean-52x band to stay clear of core-XX.
    for index in range(3):
        (n,) = num.block(1)
        ident = f"clean-52{index + 1}"
        # deliberate: the collision pair shares one id (first row registers
        # it on a scratch set, second row hits the real seen set and passes).
        rows.append(
            row(
                n=n,
                ledger="nimbus-ledger",
                ident=ident,
                name_zh=f"双账冗余{index + 1:02d}",
                name_en=f"Two Ledger Entry {index + 1:02d}",
                category="02-Engineering",
                prompt=f"plugins/core/agents/mirror-{index}.md",
                plugin="core-pack",
            )
        )
        rows.append(
            row(
                n=n,
                ledger="rivercity-ledger",
                ident=ident,
                name_zh=f"双账副本{index + 1:02d}",
                name_en=f"Two Ledger Copy {index + 1:02d}",
                category="02-Engineering",
                prompt=f"plugins/core/agents/copy-{index}.md",
                plugin="core-pack",
                seen_ids=set(),  # the deliberate repeat must not trip the guard
            )
        )
        ground["collision_ids"].append(f"expert.{ident}")
        ground["dupe_survivors"].append(f"expert.{ident}")

    # -- 3 cross-rule core twins: a BRANDED name AND a missing promptFile.
    #    L-BRAND has priority (SPEC-002 §2.6): the row is excluded by the
    #    brand rule and lands in audit/branded_excluded.json — never in
    #    broken.json — even though its promptFile is missing too.  Ids are
    #    twin-XX: unique, so this block isolates the rule-priority branch
    #    (the same-id/different-file fold lives in the collision pairs above).
    #    The clean block uses core-00..19.
    for index in range(3):
        (n,) = num.block(1)
        ident = f"twin-{20 + index:02d}"
        token = BRAND_NAME_TOKENS[index % len(BRAND_NAME_TOKENS)]
        rows.append(
            row(
                n=n,
                ledger="harborlink-ledger",
                ident=ident,
                name_zh=f"{token}核心重复{index}",
                name_en=f"{token.capitalize()} Core Duplicate {index}",
                category="02-Engineering",
                prompt=f"plugins/gone/agents/twin-{index}.md",
                plugin="core-pack",
            )
        )
        ground["brand_name"].append(f"expert.{ident}")
    # clean block core-00..19 + these three (twin ids prove the
    # rule-priority branch).

    return rows, ground


# ---------------------------------------------------------------------------
# teams.csv — 25 clean + 5 branded-name + 2 member-hit + 3 zone = 35 rows,
# 25 kept / 10 brand-excluded.
# ---------------------------------------------------------------------------


def _team_members(n: int, *, second_member: str | None = None) -> str:
    second = second_member or f"成员甲{n}"
    return (
        f"wf_root[lead] 组长{n}|主理|x|/plugins/t/agents/boss{n}.md|avatars/a.png"
        f" ;;wf_a[worker] {second}|执行|x|/plugins/t/agents/w1.md|avatars/b.png"
        f" ;;wf_b[worker] 成员乙{n}|审校|x|/plugins/t/agents/w2.md|avatars/c.png"
    )


def build_team_rows() -> tuple[list[dict[str, str]], dict[str, list[str]]]:
    rows: list[dict[str, str]] = []
    num = _Numbering()
    ground: dict[str, list[str]] = {"brand_name": [], "brand_member": [], "brand_zone": []}
    for n in num.block(25):
        rows.append(
            _row(
                n=n,
                ledger=LEDGERS[n % len(LEDGERS)],
                ident=f"team-{n:02d}",
                name_zh=f"协作小组{n:02d}",
                name_en=f"Working Group {n:02d}",
                category=CLEAN_CATEGORIES[n % len(CLEAN_CATEGORIES)],
                prompt=f"plugins/team{n % 6:02d}/nodes/boss{n:02d}.md",
                plugin=f"team-pack-{n % 8:02d}",
                expert_type="team",
                member_count="3",
                members=_team_members(n),
            )
        )
    for offset, n in enumerate(num.block(5), start=1):
        token = BRAND_NAME_TOKENS[(offset - 1) % len(BRAND_NAME_TOKENS)]
        ident = f"team-brand-{offset:02d}"
        rows.append(
            _row(
                n=n,
                ledger=LEDGERS[n % len(LEDGERS)],
                ident=ident,
                name_zh=f"{token}联名小队{n}",
                name_en=f"{token.capitalize()} Branded Squad {n}",
                category="05-Growth",
                prompt=f"plugins/team03/nodes/boss{n}.md",
                plugin="team-pack-03",
                expert_type="team",
                member_count="3",
                members=_team_members(n),
            )
        )
        ground["brand_name"].append(f"team.{ident}")
    for offset, (n, member) in enumerate(
        zip(num.block(3), ("Aurora Analyst", "Nimbus Operator", "Rivercity Broker")), start=1
    ):
        ident = f"team-hit-{offset}"
        rows.append(
            _row(
                n=n,
                ledger="harborlink-ledger",
                ident=ident,
                name_zh=f"增长小队{offset}",
                name_en=f"Growth Squad {offset}",
                category="05-Growth",
                prompt=f"plugins/team04/nodes/boss{n}.md",
                plugin="team-pack-04",
                expert_type="team",
                member_count="3",
                members=_team_members(n, second_member=member),
            )
        )
        ground["brand_member"].append(f"team.{ident}")
    for offset, n in enumerate(num.block(2), start=1):
        ident = f"team-zone-{offset:02d}"
        rows.append(
            _row(
                n=n,
                ledger=LEDGERS[n % len(LEDGERS)],
                ident=ident,
                name_zh=f"区域小组{offset:02d}",
                name_en=f"Zone Group {offset:02d}",
                category=ZONE_CATEGORY,
                prompt=f"plugins/team05/nodes/boss{n}.md",
                plugin="team-pack-05",
                expert_type="team",
                member_count="3",
                members=_team_members(n),
            )
        )
        ground["brand_zone"].append(f"team.{ident}")
    return rows, ground


# ---------------------------------------------------------------------------
# featuredScenes.csv — 1 row, with a reference to an excluded listing
# ---------------------------------------------------------------------------


def build_scene_rows() -> list[dict[str, str]]:
    return [
        {
            "version": "3",
            "lastUpdated": "2026-11-01T00:00:00Z",
            "description": "市场首页的推荐场景位与展示文案。",
            "scenes": json.dumps(
                {
                    "id": "scene-home",
                    "title": "每周精选场景",
                    "items": [
                        {
                            "listing": "expert.core-20",
                            "note": "精选位，构建后保留并带 dedupe 痕迹。",
                        },
                        {
                            "listing": "expert.brand-01",
                            "note": "该条目在构建中被 L-BRAND 排除，审计保留引用。",
                        },
                        {"listing": "expert.clean-305", "note": "正常展示。"},
                    ],
                },
                ensure_ascii=False,
            ),
        }
    ]


# ---------------------------------------------------------------------------
# body files + avatars
# ---------------------------------------------------------------------------


def write_body_files(rows: list[dict[str, str]]) -> None:
    seen: set[str] = set()
    for row in rows:
        ref = row["promptFile"]
        if not ref or ref in seen or ref.startswith("plugins/gone"):
            continue
        seen.add(ref)
        target = CORPUS / ref
        target.parent.mkdir(parents=True, exist_ok=True)
        if row["expertType"] == "team":
            target.write_text(f"# {row['displayName_en']} lead\n", encoding="utf-8")
        else:
            target.write_text(
                f"# {row['displayName_en']}\n\n"
                f"你是{row['displayName_zh']}。{row['desc_zh']}\n\n"
                f"{_words(int(hashlib.sha256(row['id'].encode()).hexdigest(), 16) % 997, 12)}\n",
                encoding="utf-8",
            )


def write_avatars(rows: list[dict[str, str]]) -> None:
    for row in rows:
        ref = row["avatar"]
        if not ref:
            continue
        target = CORPUS / ref
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG\r\n\x1a\n" + hashlib.sha256(ref.encode()).digest()[:40])


# ---------------------------------------------------------------------------


def main() -> None:
    expert_rows, expert_ground = build_expert_rows()
    team_rows, team_ground = build_team_rows()
    scene_rows = build_scene_rows()
    all_rows = expert_rows + team_rows

    expert_cols = list(EXPERT_COLUMNS)
    if any("alias_of" in row for row in expert_rows):
        expert_cols.append("alias_of")
    if any("unknownColumn" in row for row in expert_rows):
        expert_cols.append("unknownColumn")

    for name, rows, cols in (
        ("experts.csv", expert_rows, expert_cols),
        ("teams.csv", team_rows, EXPERT_COLUMNS),
        ("featuredScenes.csv", scene_rows, ["version", "lastUpdated", "description", "scenes"]),
    ):
        target = CORPUS / name
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=cols, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    write_body_files(all_rows)
    write_avatars(all_rows)

    audit = CORPUS / "audit"
    audit.mkdir(exist_ok=True)
    brand_name = sorted(set(expert_ground["brand_name"]) | set(team_ground["brand_name"]))
    brand_zone = sorted(set(expert_ground["brand_zone"]) | set(team_ground["brand_zone"]))
    brand_member = sorted(team_ground["brand_member"])
    counts = {
        "brand": len(brand_name) + len(brand_zone) + len(brand_member),
        "broken": len(expert_ground["broken"]),
        # audit dupe EVENTS (SPEC-002 §2.6 计数行): every merged row counts,
        # including the build-time same-id collision folds.
        "dupe": (
            len(expert_ground["dupe_exact"])
            + 2
            + len(expert_ground["alias_retired"])
            + len(expert_ground["collision_ids"])
        ),
    }
    # Rows removed from the catalog by the merge rules; kept() is the row
    # ledger minus these, while "dupe" stays the audit event count (per
    # SPEC-002 §2.6 an id-collision merge is also an L-DUPE event).
    merged_rows = (
        len(expert_ground["dupe_exact"])
        + 2  # the migraq-style cluster merges two rows into its survivor
        + len(expert_ground["alias_retired"])
        + len(expert_ground["collision_ids"])
    )
    # featuredScenes.csv is a curated surface, not a listing row: the
    # pipeline reads it into source.scene_rows and it never enters the
    # catalog — so kept() counts expert + team rows only.
    counts["kept"] = (
        len(expert_rows) + len(team_rows)
        - counts["brand"] - counts["broken"] - merged_rows
    )
    payload = {
        "note": "fixture baseline mirroring SPEC-002 §2.6 ratios; counts are "
        "the audit-event ledger the build must reproduce "
        "(excluded={brand,broken,dupe} + kept listings)",
        "brand_name_ids": brand_name,
        # twin ids (brand-excluded) shared with a kept survivor row —
        # core-20..22 style survivors that legitimately keep the id.
        "brand_id_survivors": sorted(set(brand_name) & set(expert_ground["core_samples"])),
        "brand_zone_ids": brand_zone,
        "brand_member_ids": brand_member,
        "broken_ids": sorted(expert_ground["broken"]),
        "dupe_exact_ids": sorted(expert_ground["dupe_exact"]),
        "dupe_cluster_ids": sorted(expert_ground["dupe_cluster"]),
        "alias_retired_ids": sorted(expert_ground["alias_retired"]),
        "collision_ids": sorted(expert_ground["collision_ids"]),
        "dupe_survivor_ids": sorted(expert_ground["dupe_survivors"]),
        "alias_survivor_ids": sorted(expert_ground["alias_survivor_ids"]),
        "merged_row_ids": sorted(
            set(expert_ground["dupe_exact"]) | set(expert_ground["dupe_cluster"])
            | set(expert_ground["alias_retired"])
            | set(expert_ground["collision_ids"])
        ),
        # ids that NEVER appear in the catalog: the retired/duplicate side
        # of each merge event.  (collision ids survive — only the loser ROW
        # disappears, under the shared id.)
        "dupe_retired_ids": sorted(
            set(expert_ground["dupe_exact"]) | set(expert_ground["dupe_cluster"])
            | set(expert_ground["alias_retired"])
        ),
        # survivor ids of every merge (kept in the catalog, carrying
        # extra.dedupe_of / alias provenance)
        "dupe_survivor_set_ids": sorted(
            set(expert_ground["dupe_survivors"]) | set(expert_ground["dupe_cluster"])
            | set(expert_ground["alias_survivor_ids"])
        ),
        "mention_only_ids": sorted(expert_ground["mention_only"]),
        "core_sample_ids": sorted(expert_ground["core_samples"]),
        "unknown_col_ids": sorted(expert_ground["unknown_col_ids"]),
        "counts": {
            **counts,
            "expert_rows": len(expert_rows),
            "team_rows": len(team_rows),
            "scene_rows": len(scene_rows),
        },
    }
    (audit / "ground-truth.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"experts={len(expert_rows)} teams={len(team_rows)} scenes={len(scene_rows)} "
        f"brand={counts['brand']} broken={counts['broken']} "
        f"dupe={counts['dupe']} kept={counts['kept']}"
    )


if __name__ == "__main__":
    main()
