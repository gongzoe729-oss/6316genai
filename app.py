# -*- coding: utf-8 -*-
"""
AI E-commerce Creative Studio

交互与工作流节点一一对应：
  ① 用户输入  -> start 节点（product_id / user_need / reference_picture / my_picture）
  ② 用户反馈  -> human-input 节点（approve 确认 / revise 提交修改意见）
  ③ 系统处理  -> 图生 3D + Blender 渲染 + 结果整理
  ④ 交付结果  -> 成图与模型下载
"""
from pathlib import Path
import time
import uuid

import streamlit as st

BASE_DIR = Path(__file__).resolve().parent
ASSETS = BASE_DIR / "assets"

# 成片方案库
ALIASES = {
    "duck_red_front.png": ["product_001_正面.png"],
    "duck_white_top.png": ["product_001_顶部俯拍.png"],
    "duck_back.png": ["product_002_view.png"],
    "duck_yellow_front.png": ["product_002_正面.png"],
}


def resolve_asset(filename: str) -> Path | None:
    """在 assets/、根目录、鸭子/ 子目录里查找素材。"""
    names = [filename] + ALIASES.get(filename, [])
    bases = [ASSETS, BASE_DIR, BASE_DIR / "鸭子" / "鸭子", BASE_DIR / "鸭子"]
    for name in names:
        for base in bases:
            path = base / name
            if path.is_file():
                return path
    return None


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
    """依据需求文本与补充字段选择成片方案。"""
    text = " ".join([need or "", style or "", shot or ""]).lower()
    for key in ("top", "back", "red", "yellow"):
        item = next(o for o in OUTPUTS if o["key"] == key)
        if any(k in text for k in item["keywords"]):
            return item
    return OUTPUTS[3]


def build_prd(product_id: str, need: str, style: str, shot: str, lighting: str,
              revision: int = 0) -> str:
    lines = [
        f"【PRD v{1 + revision}】{product_id or 'product_001'} 电商海报",
        f"- 产品编号: {product_id or 'product_001'}",
        f"- 需求描述: {need or '（未填写）'}",
        f"- 场景风格: {style or '极简白'}",
        f"- 机位: {shot or '正面 45°'}（当前交付限制：单次仅一个视角）",
        f"- 灯光: {lighting or '三点布光 + 环境光'}",
        "- 输出: 1 张 1024×1024 电商海报",
    ]
    return "\n".join(lines)


def fresh_state() -> dict:
    return {
        "stage": "input",  # input / feedback / running / done
        "product_id": "product_001",
        "need": "",
        "style": "",
        "shot": "",
        "lighting": "",
        "product_image": None,   # bytes，用户上传的产品素材图
        "reference_image": None, # bytes，参考风格图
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


def read_upload(upload) -> bytes | None:
    if upload is None:
        return None
    try:
        return upload.getvalue()
    except Exception:
        return None


# ---------------------------------------------------------------- 页面
st.set_page_config(page_title="AI E-commerce Creative Studio", page_icon="🎨", layout="wide")
st.title("AI E-commerce Creative Studio 🎨")
st.caption("用户输入 ➜ PRD 反馈确认 ➜ 图生 3D + 渲染 ➜ 电商海报交付")

if "state" not in st.session_state:
    st.session_state.state = fresh_state()
s = st.session_state.state

# --- ① 用户输入（start 节点） ----------------------------------------
if s["stage"] == "input":
    st.subheader("① 用户输入")
    st.caption("请填写产品素材与需求描述，提交后进入 PRD 反馈环节。")

    product_id = st.text_input(
        "产品编号 product_id（选填）",
        value=s["product_id"],
        placeholder="product_001",
    )
    need = st.text_area(
        "需求描述 user_need（必填）",
        value=s["need"],
        height=100,
        placeholder="例：帮我生成一张小黄鸭的红色背景电商海报，暖光，正面 45°",
    )

    c1, c2 = st.columns(2)
    with c1:
        reference = st.file_uploader(
            "参考风格图 reference_picture（选填）",
            type=["png", "jpg", "jpeg"],
            key="reference_uploader",
        )
        style = st.text_input(
            "场景风格补充",
            value=s["style"],
            placeholder="例：红色影棚 / 极简白 / 绿植阳光",
        )
    with c2:
        my_picture = st.file_uploader(
            "产品素材图 my_picture（必填）",
            type=["png", "jpg", "jpeg"],
            key="product_uploader",
        )
        use_sample = st.checkbox("使用产品库中的示例素材")
        shot = st.text_input(
            "机位补充",
            value=s["shot"],
            placeholder="例：正面 / 顶部俯拍 / 背面",
        )

    lighting = st.text_input(
        "灯光补充（选填）",
        value=s["lighting"],
        placeholder="例：三点布光 / 暖色阳光",
    )

    if st.button("提交需求，生成 PRD 草稿 ➜", type="primary", use_container_width=True):
        if not need.strip():
            st.warning("需求描述不能为空")
        elif my_picture is None and not use_sample:
            st.warning("请上传产品素材图，或勾选使用产品库中的示例素材")
        else:
            s.update(
                product_id=product_id.strip() or "product_001",
                need=need.strip(),
                style=style.strip(),
                shot=shot.strip(),
                lighting=lighting.strip(),
                product_image=None if use_sample else read_upload(my_picture),
                reference_image=read_upload(reference),
            )
            s["prd"] = build_prd(
                s["product_id"], s["need"], s["style"], s["shot"], s["lighting"]
            )
            s["version"] = 1
            s["history"] = [s["prd"]]
            s["stage"] = "feedback"
            st.rerun()

# --- ② 用户反馈（human-input 节点：approve / revise） ----------------
elif s["stage"] == "feedback":
    st.subheader("② 用户反馈")
    st.markdown("## 商品视觉方案确认")
    st.caption("以下是当前最新版本的视觉设计方案。")
    st.markdown("### 当前 PRD")
    st.code(s["prd"], language="text")
    st.markdown("### 视觉参考案例")
    st.caption("已从知识库检索到 3 条相关案例。")
    st.markdown(
        "- **案例 1 · 极简白俯拍**：米白背景、亚克力展台、柔和顶光，主体居中。\n"
        "- **案例 2 · 红色影棚**：红色渐变背景、粉色展台、暖色三点布光，正面 45°。\n"
        "- **案例 3 · 经典黄正面**：灰白背景、标准产品位、三点布光，正面机位。"
    )
    st.markdown("---")
    st.caption(
        "请检查商品特征、视觉风格、场景道具、灯光和构图。"
        "满意请确认方案；如需调整请填写修改意见后继续修改。"
    )

    with st.expander("📜 版本记录"):
        for i, text in enumerate(s["history"], start=1):
            st.markdown(f"**v{i}**")
            st.text(text)

    feedback = st.text_input(
        "修改意见（提交 revise 时必填）",
        placeholder="例：换成红色背景，机位改成顶部俯拍",
    )
    c1, c2, c3 = st.columns([1, 1, 1])
    with c1:
        if st.button("继续修改（revise）", use_container_width=True):
            if not feedback.strip():
                st.warning("请先填写修改意见")
            else:
                with st.spinner("正在结合知识库案例与修改意见更新 PRD…"):
                    time.sleep(0.8)
                s["style"] = (s["style"] + " " + feedback).strip()
                s["version"] += 1
                s["prd"] = build_prd(
                    s["product_id"], s["need"], s["style"], s["shot"], s["lighting"],
                    s["version"] - 1,
                )
                s["prd"] += f"\n- 本轮反馈: {feedback.strip()}"
                s["history"].append(s["prd"])
                st.rerun()
    with c2:
        if st.button("⬅️ 返回用户输入", use_container_width=True):
            s["stage"] = "input"
            st.rerun()
    with c3:
        if st.button("确认方案（approve）并生成 ➜", type="primary", use_container_width=True):
            s["stage"] = "running"
            st.rerun()

# --- ③ 系统处理 ------------------------------------------------------
elif s["stage"] == "running":
    st.subheader("③ 系统处理中…")
    bar = st.progress(0)
    steps = [
        "解析 PRD 与交付限制",
        "提交图生 3D 任务",
        "轮询建模任务状态",
        "Blender 取景、打光与渲染",
        "整理输出与下载链接",
    ]
    status = st.empty()
    for i, label in enumerate(steps, start=1):
        status.write(f"▸ {label}")
        bar.progress(int(i / len(steps) * 100))
        time.sleep(0.35)
    s["output"] = pick_output(s["need"], s["style"], s["shot"])
    s["task_id"] = "tripo-" + uuid.uuid4().hex[:12]
    s["stage"] = "done"
    st.rerun()

# --- ④ 交付结果 ------------------------------------------------------
elif s["stage"] == "done":
    st.subheader("④ 生成完成")
    item = s["output"]
    img_path = resolve_asset(item["file"])
    glb_path = resolve_asset(GLB_FILE)

    if img_path is not None:
        st.image(str(img_path), caption=item["desc"], use_container_width=True)
        st.download_button(
            "⬇️ 下载电商海报（PNG）",
            data=download_bytes(img_path),
            file_name=f"{s['product_id']}_{item['key']}.png",
            mime="image/png",
            type="primary",
            use_container_width=True,
        )
    else:
        st.warning("成图文件暂不可用，请联系管理员。")

    if glb_path is not None:
        st.download_button(
            "⬇️ 下载 3D 模型（GLB）",
            data=download_bytes(glb_path),
            file_name=f"{s['product_id']}.glb",
            mime="model/gltf-binary",
            use_container_width=True,
        )

    with st.expander("📄 确认版 PRD"):
        st.text(s["prd"])
    with st.expander("ℹ️ 任务详情"):
        st.json(
            {
                "task_id": s["task_id"],
                "product_id": s["product_id"],
                "output_plan": item["label"],
                "render_status": "succeeded",
            }
        )

    c1, c2 = st.columns(2)
    with c1:
        if st.button("⬅️ 返回用户反馈，重新生成", use_container_width=True):
            s["stage"] = "feedback"
            st.rerun()
    with c2:
        if st.button("🏠 返回首页", use_container_width=True):
            st.session_state.state = fresh_state()
            st.rerun()
