import json
import os
import re
import itertools
import uuid
from dataclasses import dataclass
from typing import Dict, List, Set, Optional

import streamlit as st

# =============================
# 兼容 rerun（不同版本 Streamlit）
# =============================
def rerun():
    try:
        st.rerun()
    except AttributeError:
        st.experimental_rerun()

# =============================
# 配置
# =============================
ROLE_ORDER = ("法师", "辅助", "对抗", "打野", "射手")
ROLES = list(ROLE_ORDER)
DAYS = ["周五", "周六"]

START_MIN = 12 * 60
END_MIN = 24 * 60
STEP_MIN = 30
DATA_FILE = "players_data.json"
TOP_M_PER_ROLE = 8  # 候选裁剪（越大越慢）

# =============================
# 数据结构
# =============================
@dataclass(frozen=True)
class Player:
    qq: str
    name: str
    role: str
    slots: Set[str]
    wishes: Set[str]

def min_to_str(m: int) -> str:
    return f"{m//60:02d}:{m%60:02d}"

def all_ticks() -> List[str]:
    ticks = []
    for day in DAYS:
        for t in range(START_MIN, END_MIN, STEP_MIN):
            ticks.append(f"{day} {min_to_str(t)}")
    return ticks

ALL_TICKS = all_ticks()

# =============================
# 时间解析
# =============================
def normalize_text(s: str) -> str:
    return (s or "").strip().replace(" ", "")

def parse_hhmm(x: str) -> Optional[int]:
    if re.fullmatch(r"\d{1,2}", x):
        return int(x) * 60
    if re.fullmatch(r"\d{1,2}:\d{2}", x):
        hh, mm = x.split(":")
        return int(hh) * 60 + int(mm)
    return None

def add_range_to_slots(day: str, start_m: int, end_m: int, slots: Set[str]):
    start_m = max(start_m, START_MIN)
    end_m = min(end_m, END_MIN)

    start_m = (start_m // STEP_MIN) * STEP_MIN
    if end_m % STEP_MIN != 0:
        end_m = ((end_m // STEP_MIN) + 1) * STEP_MIN
    end_m = min(end_m, END_MIN)

    for t in range(start_m, end_m, STEP_MIN):
        slots.add(f"{day} {min_to_str(t)}")

def parse_availability(text: str) -> Set[str]:
    t = normalize_text(text)
    if not t:
        return set()

    parts = re.split(r"[;，,、/\n]+", t)
    parts = [p for p in parts if p]
    slots: Set[str] = set()

    if "全天" in t and ("周五" not in t and "周六" not in t):
        for d in DAYS:
            add_range_to_slots(d, START_MIN, END_MIN, slots)
        return slots

    for p in parts:
        m_all = re.fullmatch(r"(周五|周六)全天", p)
        if m_all:
            add_range_to_slots(m_all.group(1), START_MIN, END_MIN, slots)
            continue

        m_range = re.fullmatch(r"(周五|周六)(\d{1,2}(?::\d{2})?)-(\d{1,2}(?::\d{2})?)", p)
        if m_range:
            day = m_range.group(1)
            a = parse_hhmm(m_range.group(2))
            b = parse_hhmm(m_range.group(3))
            if a is None or b is None:
                continue
            add_range_to_slots(day, a, b, slots)
            continue

        m_point = re.fullmatch(r"(周五|周六)(\d{1,2}(?::\d{2})?)", p)
        if m_point:
            day = m_point.group(1)
            a = parse_hhmm(m_point.group(2))
            if a is None:
                continue
            add_range_to_slots(day, a, a + STEP_MIN, slots)
            continue

    return slots

def parse_wishes(text: str) -> Set[str]:
    t = (text or "").strip()
    if not t:
        return set()
    parts = re.split(r"[;,，、\s]+", t)
    parts = [p.strip() for p in parts if p.strip()]
    return set(parts)

# =============================
# 持久化：保存/加载
# =============================
def default_row() -> Dict:
    return {"id": str(uuid.uuid4()), "qq": "", "name": "", "role": ROLE_ORDER[0], "avail": "周六20-24", "wish_with": ""}

def load_rows_from_file() -> List[Dict]:
    if not os.path.exists(DATA_FILE):
        return [default_row()]
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list) or len(data) == 0:
            return [default_row()]

        rows = []
        for r in data:
            rid = str(r.get("id", "")).strip() or str(uuid.uuid4())
            role = r.get("role", ROLE_ORDER[0])
            role = role if role in ROLE_ORDER else ROLE_ORDER[0]
            rows.append({
                "id": rid,
                "qq": str(r.get("qq", "")).strip(),
                "name": str(r.get("name", "")).strip(),
                "role": role,
                "avail": str(r.get("avail", "")).strip(),
                "wish_with": str(r.get("wish_with", "")).strip(),
            })
        return rows or [default_row()]
    except Exception:
        return [default_row()]

def save_rows_to_file(rows: List[Dict]) -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)

# =============================
# 分组算法（可传入初始 used 集合，实现“增量”）
# =============================
def schedule_incremental(players: List[Player], used_already: Set[str]) -> List[Dict]:
    # tick -> role -> [Player]
    tick_map: Dict[str, Dict[str, List[Player]]] = {tk: {r: [] for r in ROLE_ORDER} for tk in ALL_TICKS}
    for p in players:
        if p.qq in used_already:
            continue
        for tk in p.slots:
            if tk in tick_map:
                tick_map[tk][p.role].append(p)

    # 去重
    for tk in ALL_TICKS:
        for r in ROLE_ORDER:
            seen = set()
            uniq = []
            for p in tick_map[tk][r]:
                if p.qq not in seen:
                    seen.add(p.qq)
                    uniq.append(p)
            tick_map[tk][r] = uniq

    tick_count: Dict[str, int] = {p.qq: len(p.slots) for p in players}
    used = set(used_already)
    new_teams: List[Dict] = []

    def available_list(tk: str, role: str) -> List[Player]:
        return [p for p in tick_map[tk][role] if p.qq not in used]

    def potential(tk: str) -> int:
        return min(len(available_list(tk, r)) for r in ROLE_ORDER)

    def wish_score(team_players: List[Player]) -> int:
        qqs = {p.qq for p in team_players}
        return sum(1 for p in team_players for w in p.wishes if w in qqs)

    def scarcity_score(team_players: List[Player]) -> int:
        s = 0.0
        for p in team_players:
            c = tick_count.get(p.qq, 999999)
            s += 1.0 / max(1, c)
        return int(s * 100000)

    def pick_best_team_at_tick(tk: str) -> Optional[Dict[str, Player]]:
        cand_by_role: Dict[str, List[Player]] = {}
        for r in ROLE_ORDER:
            cands = available_list(tk, r)
            if not cands:
                return None
            cands.sort(key=lambda p: tick_count.get(p.qq, 10**9))
            cand_by_role[r] = cands[:TOP_M_PER_ROLE]

        best_total = None
        best_tuple = None
        product_lists = [cand_by_role[r] for r in ROLE_ORDER]

        for combo in itertools.product(*product_lists):
            qqs = [p.qq for p in combo]
            if len(set(qqs)) < 5:
                continue
            combo_list = list(combo)
            ws = wish_score(combo_list)
            sc = scarcity_score(combo_list)
            total = ws * 10_000_000 + sc
            if best_total is None or total > best_total:
                best_total = total
                best_tuple = combo_list

        if best_tuple is None:
            return None
        return {ROLE_ORDER[i]: best_tuple[i] for i in range(5)}

    while True:
        best_tk = None
        best_p = 0
        for tk in ALL_TICKS:
            p = potential(tk)
            if p > best_p:
                best_p = p
                best_tk = tk
        if best_tk is None or best_p == 0:
            break

        pick = pick_best_team_at_tick(best_tk)
        if pick is None:
            break

        for p in pick.values():
            used.add(p.qq)

        team_players = list(pick.values())
        qqs = {x.qq for x in team_players}
        wish_sat = sum(1 for p in team_players for w in p.wishes if w in qqs)

        new_teams.append({
            "time": best_tk,
            "team": {role: (pick[role].name, pick[role].qq) for role in ROLE_ORDER},
            "wish_satisfied": wish_sat,
        })

    return new_teams

def leftover_by_role(players: List[Player], teams: List[Dict]) -> Dict[str, List[str]]:
    used = set()
    for t in teams:
        for _, (_, qq) in t["team"].items():
            used.add(qq)
    res = {r: [] for r in ROLE_ORDER}
    for p in players:
        if p.qq not in used:
            res[p.role].append(f"{p.name}({p.qq})")
    return res

# =============================
# UI
# =============================
st.set_page_config(page_title="童话战队赛自动分组", layout="wide")
st.title("童话战队散组战队赛自动分组程序")

st.markdown(
f"""
- 点击 **开始分组/继续分组** 后，才会把当前未分配的人分组；
- 以后你继续新增人员，再点一次 **继续分组**，只会为新加入/未分配的人分新队；
- 之前已经分好的队伍 **保持不变**；
- 时间范围：周五/周六 12:00–24:00
"""
)

# 初始化
if "rows" not in st.session_state:
    st.session_state.rows = load_rows_from_file()

if "teams_locked" not in st.session_state:
    st.session_state.teams_locked = []  # 已锁定队伍
if "used_qq_locked" not in st.session_state:
    st.session_state.used_qq_locked = set()  # 已锁定使用过的人

# 顶部按钮
c1, c2, c3, c4, c5 = st.columns([1, 1, 1, 1.2, 2])

with c1:
    if st.button("📥 读取上次保存"):
        st.session_state.rows = load_rows_from_file()
        rerun()

with c2:
    if st.button("💾 保存输入"):
        save_rows_to_file(st.session_state.rows)
        st.success("已保存 players_data.json")

with c3:
    if st.button("🧹 清空输入"):
        st.session_state.rows = [default_row()]
        save_rows_to_file(st.session_state.rows)
        rerun()

with c4:
    if st.button("🔒 清空已分组"):
        # 只清空分组锁定，不清空输入
        st.session_state.teams_locked = []
        st.session_state.used_qq_locked = set()
        rerun()

with c5:
    st.caption(f"保存文件：{os.path.abspath(DATA_FILE)}")

st.divider()

# 输入区（稳定逐行）
st.subheader("1) 成员录入")

if st.button("➕ 添加一行"):
    st.session_state.rows.append({
        "id": str(uuid.uuid4()),
        "qq": "",
        "name": "",
        "role": ROLE_ORDER[0],
        "avail": "",
        "wish_with": "",
    })
    rerun()

# 确保有 id
for r in st.session_state.rows:
    if "id" not in r or not str(r["id"]).strip():
        r["id"] = str(uuid.uuid4())

new_rows = []
for r in st.session_state.rows:
    rid = r["id"]
    a, b, c, d, e, f = st.columns([1.2, 1.2, 1.0, 2.6, 1.8, 0.7])
    qq = a.text_input("QQ", value=str(r.get("qq", "")), key=f"qq_{rid}")
    name = b.text_input("昵称", value=str(r.get("name", "")), key=f"name_{rid}")
    role = c.selectbox("位置", list(ROLE_ORDER),
                       index=list(ROLE_ORDER).index(r.get("role", ROLE_ORDER[0])) if r.get("role") in ROLE_ORDER else 0,
                       key=f"role_{rid}")
    avail = d.text_input("可打时间", value=str(r.get("avail", "")), key=f"avail_{rid}")
    wish = e.text_input("想同队QQ", value=str(r.get("wish_with", "")), key=f"wish_{rid}")

    if f.button("删除", key=f"del_{rid}"):
        st.session_state.rows = [x for x in st.session_state.rows if x.get("id") != rid]
        rerun()

    new_rows.append({
        "id": rid,
        "qq": qq.strip(),
        "name": name.strip(),
        "role": role,
        "avail": avail.strip(),
        "wish_with": wish.strip(),
    })

st.session_state.rows = new_rows

st.divider()

# 构建 players（用于分组）
players: List[Player] = []
errors: List[str] = []
qq_seen = set()

for r in st.session_state.rows:
    qq = str(r.get("qq", "")).strip()
    name = str(r.get("name", "")).strip()
    role = str(r.get("role", "")).strip()
    avail = str(r.get("avail", "")).strip()
    wish_with = str(r.get("wish_with", "")).strip()

    if not (qq and name and role):
        continue

    if role not in ROLE_ORDER:
        errors.append(f"【{name}({qq})】位置不合法：{role}")
        continue

    if qq in qq_seen:
        errors.append(f"QQ号重复：{qq}")
    qq_seen.add(qq)

    slots = parse_availability(avail)
    if not slots:
        errors.append(f"【{name}({qq})】时间无法解析或为空：{avail}")

    wishes = parse_wishes(wish_with)
    wishes.discard(qq)

    players.append(Player(qq=qq, name=name, role=role, slots=slots, wishes=wishes))

if errors:
    st.warning("输入问题：\n\n- " + "\n- ".join(errors))

# 分组控制
st.subheader("2) 分组控制（增量锁定）")

btnA, btnB, btnC = st.columns([1.2, 1.2, 3])
with btnA:
    if st.button("🚀 开始分组 / 继续分组"):
        # 只对未锁定的人做增量分组
        new_teams = schedule_incremental(players, st.session_state.used_qq_locked)
        if not new_teams:
            st.info("当前未分配的人无法再组成完整队伍（可能某个位置/时间不足）。")
        else:
            # 锁定新增队伍
            st.session_state.teams_locked.extend(new_teams)
            for t in new_teams:
                for _, (_, qq) in t["team"].items():
                    st.session_state.used_qq_locked.add(qq)
        rerun()

with btnB:
    if st.button("↩️ 撤销上一次新增"):
        # 可选功能：撤销最近一次“继续分组”新增的队伍（简单起见：撤销最后一队）
        if st.session_state.teams_locked:
            last = st.session_state.teams_locked.pop()
            for _, (_, qq) in last["team"].items():
                st.session_state.used_qq_locked.discard(qq)
            rerun()

with btnC:
    st.caption("说明：只有点击按钮才会分组；之后新增人员不会影响已分好的队伍，直到你再次点击继续分组。")

# 展示结果
st.subheader("3) 已锁定分组结果（不会改变）")
teams = st.session_state.teams_locked

st.write(f"当前已锁定队伍数：{len(teams)}")

for i, t in enumerate(teams, start=1):
    with st.container():
        st.markdown(f"### 第 {i} 队 — 🕒 {t['time']}")
        st.caption(f"满足的想同队关系数：{t.get('wish_satisfied', 0)}")
        for role in ROLE_ORDER:
            nm, q = t["team"][role]
            st.write(f"- **{role}**：{nm}（{q}）")
        st.markdown("---")


# 未分配池
st.subheader("4) 未分配人员（可继续加人再分）")
used_locked = set(st.session_state.used_qq_locked)
unassigned = [p for p in players if p.qq not in used_locked]
counts = {r: 0 for r in ROLE_ORDER}
for p in unassigned:
    counts[p.role] += 1
st.write("未分配人数（按位置）：", counts)

for p in unassigned:
    st.write(f"- {p.role}：{p.name}（{p.qq}），可用时间段数：{len(p.slots)}")
