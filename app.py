# -*- coding: utf-8 -*-
"""
AI E-commerce Creative Studio —— 前端 v3.0

v3.0（云端闭环准备）：
- 运行中自动轮询（st.fragment run_every=5s），无需手动刷新
- 任务恢复：job_id 写入 URL（?job_id=xxx），刷新/切屏/分享链接自动找回任务；
  首页也有手动输入 job_id 的恢复入口
- 结果页可刷新短期签名模型下载链接（download-link 接口）
- 任务恢复/轮询/链接刷新均按 Tripo 适配服务 openapi.json 实现
  （GET /v1/tripo/jobs/{job_id}、POST /v1/tripo/assets/{asset_id}/download-link）

v2.x 已有：
- 四阶段会话流：输入 -> PRD确认循环(多轮修订+needs_confirmation勾选) -> 运行 -> 结果
- 每步可返回上一步（保留预填）；机位/灯光/场景风格显式输入
- 结果页下载图片 + 返回首页；缓存图缺失占位不崩页；旧会话兼容防护
"""
import os

import streamlit as st

# 防御式 import：api_client.py 版本滞后时降级运行，不整页崩溃
import api_client as _ac

Job = _ac.Job
MockBackend = _ac.MockBackend
DifyWorkflowClient = getattr(_ac, "DifyWorkflowClient", None)
TripoServiceClient = getattr(_ac, "TripoServiceClient", None)
_API_CLIENT_OUTDATED = TripoServiceClient is None  # 旧版 api_client 缺少 v3.0 类

# ===================== 后端切换：联调后改这一行 =====================
BACKEND = MockBackend()
# BACKEND = DifyWorkflowClient(
#     base_url=st.secrets["DIFY_BASE_URL"],
#     api_key=st.secrets["DIFY_API_KEY"],
#     tripo_service=TripoServiceClient(   # 任务恢复/轮询/刷新链接走适配服务
#         base_url=st.secrets["TRIPO_SERVICE_BASE_URL"],
#         token=st.secrets["TRIPO_SERVICE_TOKEN"],
#     ),
# )
# ====================================================================

st.set_page_config(page_title="AI E-commerce Creative Studio", page_icon="🎨", layout="wide")
st.title("AI E-commerce Creative Studio 🎨")
if _API_CLIENT_OUTDATED:
    st.warning(
        "检测到 api_client.py 为旧版本：任务恢复/链接刷新功能已自动降级。"
        "请将最新 api_client.py 与 app.py 一起提交部署。"
    )
st.caption("产品图 ➜ PRD 确认 ➜ 图生 3D（Tripo）➜ Blender 渲染 ➜ 电商海报")

# ---------- 会话状态 ----------
if "job" not in st.session_state:
    st.session_state.job = None

# ---------- 任务恢复：URL 带 ?job_id=xxx 时自动找回 ----------
# 手机切屏/刷新/把链接发给别人，都能恢复到任务当前状态
if st.session_state.job is None and st.query_params.get("job_id"):
    _jid = st.query_params["job_id"]
    try:
        st.session_state.job = BACKEND.resume_job(_jid)
    except Exception as e:
        st.warning(f"任务恢复失败（{e}），可重新发起任务。")
        st.query_params.clear()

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
    for _f in ("job_id", "asset_id", "tripo_task_id", "model_url"):
        if not hasattr(job, _f):
            setattr(job, _f, "")
    if not hasattr(job, "progress"):
        job.progress = 0.0


def _reset_to_home():
    """清空会话和 URL 参数，回到首页。"""
    st.session_state.job = None
    st.query_params.clear()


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

    # ---- 找回历史任务（会话丢失后用 job_id 恢复）----
    with st.expander("🔎 找回之前的任务（有任务编号 job_id 时点这里）"):
        _recover_id = st.text_input("任务编号 job_id", key="recover_job_id")
        if st.button("查询任务状态"):
            if not _recover_id.strip():
                st.error("请输入任务编号。")
            else:
                try:
                    st.session_state.job = BACKEND.resume_job(_recover_id.strip())
                    st.query_params["job_id"] = _recover_id.strip()
                    st.rerun()
                except Exception as e:
                    st.error(f"未找到任务或查询失败：{e}")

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
        _reset_to_home()
        st.rerun()
    if job.job_id:
        # 把 job_id 写进 URL：刷新/切屏/分享链接都能恢复任务
        if st.query_params.get("job_id") != job.job_id:
            st.query_params["job_id"] = job.job_id
        st.caption(f"任务编号：`{job.job_id}`（刷新页面或保存链接可随时恢复进度）")

    @st.fragment(run_every=5)  # 每 5 秒自动轮询，无需手动刷新
    def _running_panel(job):
        steps = ["PRD 已确认", "提交 Tripo 图生 3D", "查询模型（最多 30 次）", "Blender 渲染"]
        st.write(job.message or "任务已提交，等待后端返回…")
        st.progress(min(1.0, (job.progress or 0.0) / 100.0))
        for s in steps:
            st.write(f"▸ {s}")
        try:
            BACKEND.poll_status(job)
        except NotImplementedError:
            st.info("等待后端 API 就绪（当前为 Mock 模式）。")
            return
        except Exception as e:
            st.warning(f"状态查询暂时失败：{e}（5 秒后自动重试）")
            return
        if job.stage == "done":
            try:
                BACKEND.get_result(job)
            except NotImplementedError:
                pass
            st.rerun(scope="app")  # 任务完成，整页进入结果阶段

    _running_panel(job)
    st.caption("⏳ Tripo 建模 + Blender 渲染需要几分钟，页面每 5 秒自动更新。")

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
                "job_id": job.job_id,
                "asset_id": job.asset_id,
                "tripo_task_id": job.tripo_task_id,
                "model_url": job.model_url,
                "render_status": job.render_status,
            })
        # 签名链接过期时刷新（Tripo model_url 短期有效）
        if job.asset_id and job.model_url:
            if st.button("🔄 刷新模型下载链接（链接过期时点这里）"):
                try:
                    BACKEND.refresh_download_link(job)
                    st.success("已刷新下载链接。")
                except NotImplementedError:
                    st.info("当前后端暂不支持刷新（Mock 模式链接不过期）。")
                except Exception as e:
                    st.error(f"刷新失败：{e}")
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
            _reset_to_home()
            st.rerun()

st.sidebar.header("系统状态")
st.sidebar.metric("后端模式", type(BACKEND).__name__.replace("Backend", " Mock").replace("Client", " Dify"))
st.sidebar.caption("MVP 范围：不透明圆柱护肤品瓶 / 单产品单场景 / 单机位单图。"
                   " 多机位、转盘视频为后期功能。")
