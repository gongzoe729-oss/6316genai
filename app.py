# -*- coding: utf-8 -*-
"""
AI E-commerce Creative Studio —— 前端 v2.1

本版新增（体验反馈）：
1. 每一步都有「返回上一步」：PRD确认->输入（保留已填内容）/ 运行中->放弃回输入 / 结果->PRD确认
2. 输入区增加「场景风格」自由文本框，PRD 直接采用，不再凭空推断
3. PRD 多轮修改交互：
   - needs_confirmation（交付需求识别节点输出的确认项）逐条勾选后才能确认
   - 修改意见 -> 生成 v+1 草稿，附修订历史
4. 结果页：下载图片按钮 + 返回首页按钮
"""
import os

import streamlit as st

from api_client import Job, MockBackend, DifyWorkflowClient  # noqa: F401

# ===================== 后端切换：联调后改这一行 =====================
BACKEND = MockBackend()
# BACKEND = DifyWorkflowClient(
#     base_url=st.secrets["DIFY_BASE_URL"],
#     api_key=st.secrets["DIFY_API_KEY"],
# )
# ====================================================================

st.set_page_config(page_title="AI E-commerce Creative Studio", page_icon="🎨", layout="wide")
st.title("AI E-commerce Creative Studio 🎨")
st.caption("产品图 ➜ PRD 确认 ➜ 图生 3D（Tripo）➜ Blender 渲染 ➜ 电商海报")

# ---------- 会话状态 ----------
if "job" not in st.session_state:
    st.session_state.job = None

job: "Job | None" = st.session_state.job

# ---- 旧版本兼容防护 ----
# 场景1：只更新了 app.py、api_client.py 还是旧版（Job 类缺新字段）
# 场景2：浏览器里残留旧会话的 Job 对象
# 两种情况都动态补齐字段，避免 AttributeError 崩页
if job is not None:
    if not hasattr(job, "scene_style"):
        job.scene_style = ""
    if not hasattr(job, "shot"):
        job.shot = ""
    if not hasattr(job, "lighting"):
        job.lighting = ""
    if not hasattr(job, "needs_confirmation"):
        job.needs_confirmation = []
    if not hasattr(job, "prd_history") or not job.prd_history:
        job.prd_history = [job.prd] if getattr(job, "prd", "") else []
    if not hasattr(job, "prd_version") or job.prd_version < 1:
        job.prd_version = len(job.prd_history) or 1


def _load_image_bytes(url: str):
    """本地路径或 http URL 统一读成 bytes，供 st.download_button 使用。"""
    if url.startswith(("http://", "https://")):
        import requests
        try:
            r = requests.get(url, timeout=30)
            r.raise_for_status()
            return r.content
        except Exception:
            return None
    if os.path.exists(url):
        with open(url, "rb") as f:
            return f.read()
    return None


# ===================== 阶段 1：输入 =====================
if job is None or job.stage == "input":
    # 「返回上一步」回到这里时，用 job 预填已输入内容
    _returning = job is not None
    with st.form("input_form"):
        st.subheader("① 输入")
        if _returning:
            st.caption("↩️ 已返回输入步骤，之前的输入已保留，可继续调整。")
        col1, col2 = st.columns(2)
        with col1:
            my_picture = st.file_uploader(
                "产品素材图（必填）",
                type=["png", "jpg", "jpeg", "webp"],
            )
            if _returning and getattr(job, "_product_image", None) is not None:
                st.caption(f"已保留上次上传的产品图：{job._product_image.name}，如需更换请重新上传")
        with col2:
            reference_picture = st.file_uploader(
                "参考风格图（选填）",
                type=["png", "jpg", "jpeg", "webp"],
            )
        product_id = st.text_input(
            "产品编号（选填）",
            value=job.product_id if _returning else "product_001",
        )
        scene_style = st.text_input(
            "场景风格（选填，自然语言描述）",
            value=job.scene_style if _returning else "",
            placeholder="例：奢华大理石底座暖光 / 绿植阳光 / clean studio",
        )
        shot = st.text_input(
            "机位（选填）",
            value=job.shot if _returning and hasattr(job, "shot") else "",
            placeholder="例：正面 / 左前 45° / 顶部俯拍（单图 MVP：一次仅支持一个视角）",
        )
        lighting = st.text_input(
            "灯光（选填）",
            value=job.lighting if _returning and hasattr(job, "lighting") else "",
            placeholder="例：三点布光 / 暖色阳光 / 冷色影棚光",
        )
        user_need = st.text_area(
            "创作需求（必填，自然语言）",
            value=job.user_need if _returning else "",
            placeholder="例：正面 45° 拍摄，1:1 画幅，突出瓶身质感",
        )
        submitted = st.form_submit_button("🚀 开始生成", use_container_width=True)

    if submitted:
        # 返回重填场景：未重新上传则沿用上次的图
        effective_image = my_picture or (job._product_image if _returning else None)
        if effective_image is None:
            st.error("产品素材图为必填：Tripo 图生 3D 强依赖图片输入。")
        elif not (user_need or "").strip():
            st.error("请填写创作需求（user_need）。")
        else:
            if not _returning:
                job = Job(user_need.strip(), product_id.strip())
                st.session_state.job = job
            job.user_need = user_need.strip()
            job.product_id = product_id.strip() or "product_001"
            job.scene_style = scene_style.strip()
            job.shot = shot.strip()
            job.lighting = lighting.strip()
            job._product_image = effective_image
            job._reference_image = reference_picture or getattr(job, "_reference_image", None)
            BACKEND.generate_prd(job, effective_image, job._reference_image)
            st.rerun()

# ===================== 阶段 2：PRD 确认循环 =====================
elif job.stage == "prd_review":
    st.subheader("② PRD 确认")
    if st.button("⬅️ 返回上一步（修改输入）"):
        job.stage = "input"
        st.rerun()
    st.info("先对齐，再花钱：确认方案后才会提交 Tripo 生成与 Blender 渲染。")

    # 修订历史（多轮循环的可视化）
    if len(job.prd_history) > 1:
        with st.expander(f"📜 修订历史（共 {len(job.prd_history) - 1} 轮修改）"):
            for v, text in enumerate(job.prd_history[:-1], 1):
                st.markdown(f"**v{v}**")
                st.markdown(text)
                st.divider()

    with st.container(border=True):
        st.markdown(job.prd)

    # needs_confirmation：来自工作流「交付需求识别」节点
    # （如：一次仅支持一个视角 / 当前不支持视频），逐条勾选确认
    checks = []
    if job.needs_confirmation:
        st.warning("以下限制或歧义需要你逐条确认：")
        for i, item in enumerate(job.needs_confirmation):
            checks.append(st.checkbox(item, key=f"confirm_v{job.prd_version}_{i}"))

    col1, col2 = st.columns(2)
    with col1:
        all_checked = (not job.needs_confirmation) or all(checks)
        if st.button(
            "✅ 确认方案，开始渲染",
            type="primary",
            use_container_width=True,
            disabled=not all_checked,
        ):
            BACKEND.confirm_prd(job)
            st.rerun()
        if not all_checked:
            st.caption("请先勾选上方全部确认项。")
    with col2:
        with st.popover("✏️ 继续修改", use_container_width=True):
            feedback = st.text_area(
                "修改意见",
                placeholder="例：换成冷色调灯光 / 机位改为顶部俯拍",
            )
            if st.button(f"提交修改（生成 v{job.prd_version + 1}）", type="primary"):
                if not feedback.strip():
                    st.error("请填写修改意见。")
                else:
                    BACKEND.revise_prd(job, feedback.strip())
                    st.rerun()

# ===================== 阶段 3：任务进行中 =====================
elif job.stage == "running":
    st.subheader("③ 任务进行中")
    if st.button("⬅️ 放弃本次任务，返回输入"):
        st.session_state.job = None
        st.rerun()
    steps = ["PRD 已确认", "提交 Tripo 图生 3D", "查询模型（最多 30 次）", "Blender 渲染"]
    st.write(job.message or "任务已提交，等待后端返回…")
    with st.status("生成中…（Tripo 建模 + Blender 渲染需要几分钟）") as status_box:
        for s in steps:
            st.write(f"▸ {s}")
        BACKEND.poll_status(job)
        if job.stage == "done":
            status_box.update(label="任务完成", state="complete")
    if job.stage == "done":
        BACKEND.get_result(job)
        st.rerun()
    else:
        st.page_link("app.py", label="刷新页面查看进度", icon="🔄")

# ===================== 阶段 4：结果 =====================
elif job.stage == "done":
    st.subheader("④ 结果")
    if job.status == "success":
        st.success("生成成功 🎉")
        # outputs 列表渲染：当前单图，后期多机位/视频直接扩充列表即可
        for out in job.outputs:
            if out["type"] == "image":
                _url = out["url"]
                if _url.startswith(("http://", "https://")) or os.path.exists(_url):
                    st.image(_url, caption=out.get("caption", ""), use_container_width=True)
                else:
                    st.warning(
                        f"缓存图缺失：{_url}\n\n请把 p1~p3 × clean/luxury/botanical "
                        "共 9 张演示图放入仓库 `assets/` 目录（与 app.py 同级）。"
                    )
            elif out["type"] == "video":
                st.video(out["url"])

        # ---- 下载按钮 ----
        for out in job.outputs:
            if out["type"] != "image":
                continue
            _bytes = _load_image_bytes(out["url"])
            _name = os.path.basename(out["url"].split("?")[0]) or "poster.png"
            if _bytes:
                st.download_button(
                    "⬇️ 下载图片",
                    data=_bytes,
                    file_name=_name,
                    mime="image/png",
                    use_container_width=True,
                    key=f"dl_{_name}",
                )
            else:
                st.caption("图片文件不可用，暂无法下载（见上方提示）。")

        with st.expander("📄 确认版 PRD"):
            st.markdown(job.confirmed_prd or job.prd)
        with st.expander("ℹ️ 任务信息（联调对账用）"):
            st.json({
                "tripo_task_id": job.tripo_task_id,
                "model_url": job.model_url,
                "render_status": job.render_status,
            })
    else:
        # 失败分支：Tripo未成功 / GLB下载失败 / PRD不符限制 / PRD未确认
        st.error(f"生成未完成：{job.error_message or job.render_status or job.status}")

    col1, col2 = st.columns(2)
    with col1:
        if st.button("⬅️ 返回上一步（修改 PRD 重渲）"):
            job.stage = "prd_review"
            job.status = "pending"
            st.rerun()
    with col2:
        if st.button("🏠 返回首页"):
            st.session_state.job = None
            st.rerun()

st.sidebar.header("系统状态")
st.sidebar.metric("后端模式", type(BACKEND).__name__.replace("Backend", " Mock").replace("Client", " Dify"))
st.sidebar.caption("MVP 范围：不透明圆柱护肤品瓶 / 单产品单场景 / 单机位单图。"
                   " 多机位、转盘视频为后期功能。")
