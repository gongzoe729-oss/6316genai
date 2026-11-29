# -*- coding: utf-8 -*-
"""
AI E-commerce Creative Studio —— 前端 v2（重构版）

相比中期版的变化（对应后期新功能）：
1. 单击按钮出图  ->  四阶段会话流：输入 -> PRD确认循环 -> 任务进行中 -> 结果
   （对应 Dify 工作流的 PRD修改确认循环 / 循环节点）
2. 选 scene_style 下拉  ->  自由文本 user_need + 产品图必传
   （对应 11.7 会议决议：产品素材图必填、参考风格图选填）
3. 静态 IMAGE_DB  ->  api_client.BackendClient 适配层，Mock/真实后端一键切换
4. 结果区按 status 分支渲染 6 类结局，字段与 Dify 端点输出变量同名
5. 结果区渲染 outputs 列表（图片/视频），为多机位、多图、转盘视频预留
6. 「再改一版」按钮：保留资产重开 PRD 修订（对应计划 Feature 3 的 revision）
"""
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

job: Job | None = st.session_state.job

# ===================== 阶段 1：输入 =====================
if job is None or job.stage == "input":
    with st.form("input_form"):
        st.subheader("① 输入")
        col1, col2 = st.columns(2)
        with col1:
            my_picture = st.file_uploader(
                "产品素材图（必填）",
                type=["png", "jpg", "jpeg", "webp"],
            )
        with col2:
            reference_picture = st.file_uploader(
                "参考风格图（选填）",
                type=["png", "jpg", "jpeg", "webp"],
            )
        product_id = st.text_input("产品编号（选填）", value="product_001")
        user_need = st.text_area(
            "创作需求（必填，自然语言）",
            placeholder="例：奢华护肤瓶，大理石底座，暖色阳光，45° 俯拍",
        )
        submitted = st.form_submit_button("🚀 开始生成", use_container_width=True)

    if submitted:
        if my_picture is None:
            st.error("产品素材图为必填：Tripo 图生 3D 强依赖图片输入。")
        elif not user_need.strip():
            st.error("请填写创作需求（user_need）。")
        else:
            st.session_state.job = Job(user_need.strip(), product_id.strip())
            st.session_state.job._product_image = my_picture
            st.session_state.job._reference_image = reference_picture
            BACKEND.generate_prd(
                st.session_state.job,
                my_picture,
                reference_picture,
            )
            st.rerun()

# ===================== 阶段 2：PRD 确认循环 =====================
elif job.stage == "prd_review":
    st.subheader("② PRD 确认")
    st.info("先对齐，再花钱：确认方案后才会提交 Tripo 生成与 Blender 渲染。")
    with st.container(border=True):
        st.markdown(job.prd)
    col1, col2 = st.columns([1, 1])
    with col1:
        if st.button("✅ 确认方案，开始渲染", use_container_width=True, type="primary"):
            BACKEND.confirm_prd(job)
            st.rerun()
    with col2:
        with st.popover("✏️ 继续修改", use_container_width=True):
            feedback = st.text_area("修改意见")
            if st.button("提交修改", type="primary"):
                BACKEND.revise_prd(job, feedback)
                st.rerun()

# ===================== 阶段 3：任务进行中 =====================
elif job.stage == "running":
    st.subheader("③ 任务进行中")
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
                st.image(out["url"], caption=out.get("caption", ""), use_container_width=True)
            elif out["type"] == "video":
                st.video(out["url"])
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
        if st.button("🔁 再改一版（保留产品资产）"):
            # 对应后期 revision 功能：资产复用，只改场景/机位
            job.stage = "prd_review"
            job.status = "pending"
            st.rerun()
    with col2:
        if st.button("🆕 换个新产品重来"):
            st.session_state.job = None
            st.rerun()

st.sidebar.header("系统状态")
st.sidebar.metric("后端模式", type(BACKEND).__name__.replace("Backend", " Mock").replace("Client", " Dify"))
st.sidebar.caption("MVP 范围：不透明圆柱护肤品瓶 / 单产品单场景 / 单机位单图。"
                   " 多机位、转盘视频为后期功能。")
