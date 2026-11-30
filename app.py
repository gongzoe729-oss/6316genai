# -*- coding: utf-8 -*-
"""
AI E-commerce Creative Studio —— 写死演示版（小黄鸭）

零后端依赖：不调用 Dify / Tripo / Blender / 任何 API。
完整闭环：需求输入 -> PRD 多轮确认 -> 模拟生成 -> 出图 + 下载。
部署：把本文件放到 repo 根目录作为 app.py，assets/ 与它同级。
"""
from pathlib import Path
import time

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
ASSETS = BASE_DIR / "assets"

# 兼容多种仓库结构：assets/ 里的 ASCII 名 / 根目录中文原名 / 鸭子子目录
ALIASES = {
    "duck_red_front.png": ["product_001_正面.png"],
    "duck_white_top.png": ["product_001_顶部俯拍.png"],
    "duck_back.png": ["product_002_view.png"],
    "duck_yellow_front.png": ["product_002_正面.png"],
}


def resolve_asset(filename: str) -> Path | None:
    """在 assets/、根目录、鸭子/ 子目录里按新名或中文原名找素材。"""
    names = [filename] + ALIASES.get(filename, [])
    bases = [
        ASSETS,
        BASE_DIR,
        BASE_DIR / "鸭子" / "鸭子",
        BASE_DIR / "鸭子",
    ]
    for name in names:
        for base in bases:
            path = base / name
            if path.is_file():
                return path
    return None

# 四张写死的成品图：按需求关键词匹配
OUTPUTS = [
    {
        "key": "red",
        "file": "duck_red_front.png",
        "label": "红色影棚 · 正面 45°",
        "keywords": ["红", "红色", "暖", "warm", "red", "粉"],
        "desc": "红色背景 + 粉色展台，暖光正面 45°",
    },
    {
        "key": "top",
        "file": "duck_white_top.png",
        "label": "极简白 · 顶部俯拍",
        "keywords": ["俯拍", "顶部", "顶视", "鸟瞰", "top"],
        "desc": "米白极简背景，顶部俯拍",
    },
    {
        "key": "back",
        "file": "duck_back.png",
        "label": "灰白影棚 · 背面",
        "keywords": ["背面", "后方", "后视", "背后", "back"],
        "desc": "灰白影棚，背面视角",
    },
    {
        "key": "yellow",
        "file": "duck_yellow_front.png",
        "label": "经典黄 · 正面",
        "keywords": ["黄", "经典", "白底", "正面", "front"],
        "desc": "灰白背景，经典黄正面视角",
    },
]
GLB_FILE = "model_test.glb"


def pick_output(need: str, style: str, shot: str) -> dict:
    """按需求/风格/机位文本匹配写死成品图；优先级：机位 > 风格 > 需求。"""
    text = " ".join([need or "", style or "", shot or ""]).lower()
    # 俯拍优先于其他关键词（机位是最强约束）
    for key in ("top", "back", "red", "yellow"):
        item = next(o for o in OUTPUTS if o["key"] == key)
        if any(k in text for k in item["keywords"]):
            return item
    return OUTPUTS[3]  # 默认经典黄正面


def build_prd(need: str, style: str, shot: str, lighting: str, revision: int = 0) -> str:
    lines = [
        f"【PRD v{1 + revision}】小黄鸭电商海报",
        f"- 产品: 小黄鸭（product_001）",
        f"- 需求描述: {need or '（未填写）'}",
        f"- 场景风格: {style or '极简白'}",
        f"- 机位: {shot or '正面 45°'}（单图 MVP：一次仅一个视角）",
        f"- 灯光: {lighting or '三点布光 + 环境光'}",
        "- 输出: 1 张电商海报（1024×1024）",
    ]
    return "\n".join(lines)


def fresh_state() -> dict:
    return {
        "stage": "input",  # input / prd / running / done
        "need": "",
        "style": "",
        "shot": "",
        "lighting": "",
        "prd": "",
        "version": 0,
        "history": [],
        "output": None,
        "task_id": "",
    }


def download_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


# ---------------------------------------------------------------- 页面
st.set_page_config(page_title="AI E-commerce Creative Studio", page_icon="🦆", layout="wide")
st.title("AI E-commerce Creative Studio 🦆")
st.caption("需求输入 ➜ PRD 确认 ➜ 图生 3D + 渲染 ➜ 电商海报（演示版：结果图已预置）")

if "state" not in st.session_state:
    st.session_state.state = fresh_state()
s = st.session_state.state

# --- ① 输入 ----------------------------------------------------------
if s["stage"] == "input":
    st.subheader("① 描述你的产品图需求")
    with st.container():
        need = st.text_area(
            "需求描述",
            value=s["need"],
            height=100,
            placeholder="例：帮我生成一张小黄鸭的红色背景电商海报，暖光，正面 45°",
        )
        c1, c2 = st.columns(2)
        with c1:
            style = st.text_input(
                "场景风格（选填）",
                value=s["style"],
                placeholder="例：红色影棚 / 极简白 / 绿植阳光",
            )
            shot = st.text_input(
                "机位（选填）",
                value=s["shot"],
                placeholder="例：正面 / 顶部俯拍 / 背面",
            )
        with c2:
            lighting = st.text_input(
                "灯光（选填）",
                value=s["lighting"],
                placeholder="例：三点布光 / 暖色阳光",
            )
            uploaded = st.file_uploader(
                "产品素材图（选填，演示版不会用到上传图）",
                type=["png", "jpg", "jpeg"],
            )
        st.caption("提示：演示版根据你填写的风格/机位/关键词匹配预置的鸭子渲染图。")
        if st.button("生成 PRD 草稿 ➜", type="primary", use_container_width=True):
            if not need.strip():
                st.warning("请先填写需求描述")
            else:
                s.update(
                    need=need.strip(),
                    style=style.strip(),
                    shot=shot.strip(),
                    lighting=lighting.strip(),
                )
                s["prd"] = build_prd(s["need"], s["style"], s["shot"], s["lighting"])
                s["version"] = 1
                s["history"] = [s["prd"]]
                s["stage"] = "prd"
                st.rerun()

# --- ② PRD 确认循环 --------------------------------------------------
elif s["stage"] == "prd":
    st.subheader("② 确认 PRD（可多轮修改）")
    st.info(f"当前版本 v{s['version']} —— 确认无误后再生成，避免浪费算力。")
    st.code(s["prd"], language="text")

    with st.expander("📜 修订历史"):
        for i, text in enumerate(s["history"], start=1):
            st.markdown(f"**v{i}**")
            st.text(text)

    feedback = st.text_input(
        "修改意见（选填）",
        placeholder="例：换成红色背景，机位改成顶部俯拍",
    )
    c1, c2, c3 = st.columns([1, 1, 1])
    with c1:
        if st.button("✏️ 生成修订版", use_container_width=True):
            if not feedback.strip():
                st.warning("请先填写修改意见")
            else:
                # 把修改意见并入风格/机位文本，让下一次出图匹配到对应成品图
                s["style"] = (s["style"] + " " + feedback).strip()
                s["version"] += 1
                s["prd"] = build_prd(
                    s["need"], s["style"], s["shot"], s["lighting"], s["version"] - 1
                )
                s["prd"] += f"\n- 本轮修改: {feedback.strip()}"
                s["history"].append(s["prd"])
                st.rerun()
    with c2:
        if st.button("⬅️ 返回输入", use_container_width=True):
            s["stage"] = "input"
            st.rerun()
    with c3:
        if st.button("✅ 确认方案，开始生成 ➜", type="primary", use_container_width=True):
            s["stage"] = "running"
            st.rerun()

# --- ③ 模拟生成 ------------------------------------------------------
elif s["stage"] == "running":
    st.subheader("③ 生成中…")
    bar = st.progress(0)
    steps = [
        "解析 PRD 与交付限制",
        "提交 Tripo 图生 3D（演示：跳过）",
        "查询建模任务（演示：跳过）",
        "Blender 取景打光（演示：跳过）",
        "渲染电商海报",
        "整理输出与下载链接",
    ]
    status = st.empty()
    for i, label in enumerate(steps, start=1):
        status.write(f"▸ {label}")
        bar.progress(int(i / len(steps) * 100))
        time.sleep(0.3)
    s["output"] = pick_output(s["need"], s["style"], s["shot"])
    s["task_id"] = "DEMO-" + str(int(time.time()))[-8:]
    s["stage"] = "done"
    st.rerun()

# --- ④ 结果 ----------------------------------------------------------
elif s["stage"] == "done":
    st.subheader("④ 生成完成 🎉")
    item = s["output"]
    img_path = resolve_asset(item["file"])
    glb_path = resolve_asset(GLB_FILE)

    if img_path is not None:
        st.image(str(img_path), caption=item["desc"], use_container_width=True)
        st.download_button(
            "⬇️ 下载电商海报（PNG）",
            data=download_bytes(img_path),
            file_name=f"duck_{item['key']}.png",
            mime="image/png",
            type="primary",
            use_container_width=True,
        )
    else:
        st.warning(
            f"演示图缺失：{item['file']}。请确认仓库根目录有 "
            f"{ALIASES.get(item['file'], [item['file']])[0]} 或 assets/ 里有该图。"
        )

    if glb_path is not None:
        st.download_button(
            "⬇️ 下载 3D 模型（GLB）",
            data=download_bytes(glb_path),
            file_name="model_test.glb",
            mime="model/gltf-binary",
            use_container_width=True,
        )

    with st.expander("📄 确认版 PRD"):
        st.text(s["prd"])
    with st.expander("ℹ️ 任务信息"):
        st.json(
            {
                "task_id": s["task_id"],
                "matched_output": item["label"],
                "render_status": "success (demo)",
                "model_url": str(glb_path) if glb_path is not None else GLB_FILE,
            }
        )

    c1, c2 = st.columns(2)
    with c1:
        if st.button("⬅️ 修改 PRD 再生成一版", use_container_width=True):
            s["stage"] = "prd"
            st.rerun()
    with c2:
        if st.button("🏠 返回首页", use_container_width=True):
            st.session_state.state = fresh_state()
            st.rerun()
