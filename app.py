# -*- coding: utf-8 -*-
"""
AI E-commerce Creative Studio

页面沿用 11.30 版（d6dd62a）的四阶段交互：
  ① 用户输入  -> Dify start 节点（product_id / user_need / my_picture / reference_picture）
  ② PRD 反馈  -> Dify human-input 节点（approve 确认 / revise 修改，可多轮）
  ③ 机位选择  -> Dify human-input 节点（render）
  ④ 交付结果  -> Dify 返回的真实渲染图（Tripo 图生 3D + Blender 渲染）

字段、PRD 内容、机位选项、输出图片全部来自 Dify 接口，页面不写死。
"""
import io
import re
import uuid
import zipfile

import streamlit as st

import dify_client as dc


# ---------------------------------------------------------------- 工具
def _user():
    if "dc_uid" not in st.session_state:
        st.session_state.dc_uid = "streamlit-" + uuid.uuid4().hex[:8]
    return st.session_state.dc_uid


def _clean(text):
    """去掉 Dify 表单内容里的输出占位符 {{#$output.xxx#}}。"""
    return re.sub(r"\{\{#\$output\.[^#]+#\}\}", "", text or "").strip()


def _actions(form_def):
    return [a.get("id") for a in (form_def.get("user_actions") or [])]


def _extract_images(outputs):
    """递归扫描 outputs，找 URL / base64 图片引用，不写死 key。"""
    found = []

    def walk(x):
        if isinstance(x, str):
            s = x.strip()
            if (s.startswith(("http://", "https://", "data:image/", "mock://"))
                    and s not in found):
                found.append(s)
        elif isinstance(x, (list, tuple)):
            for i in x:
                walk(i)
        elif isinstance(x, dict):
            for v in x.values():
                walk(v)

    walk(outputs)
    return found


def fresh_state():
    return {
        "stage": "input",          # input / feedback / angle / running / done
        "product_id": "product_001",
        "need": "", "style": "", "shot": "", "lighting": "",
        "product_image": None, "reference_image": None,
        "prd": "", "version": 0, "history": [],
        "run_id": "", "task_id": "", "form_token": "", "form_def": None,
        "image_urls": [], "error": "",
    }


def reset_state():
    st.session_state.state = fresh_state()
    st.session_state.pop("dc_uid", None)


# ---------------------------------------------------------------- Dify 驱动
def _compose_need(s):
    """把补充字段拼进 user_need，让工作流的 LLM 拿到完整需求。"""
    parts = [s["need"]]
    if s["style"]:
        parts.append("场景风格：" + s["style"])
    if s["shot"]:
        parts.append("机位：" + s["shot"])
    if s["lighting"]:
        parts.append("灯光：" + s["lighting"])
    return "；".join(parts)


def apply_result(s, result):
    """把 start/resume 的返回写入状态并推进阶段。"""
    s["run_id"] = result.get("workflow_run_id") or s["run_id"]
    s["task_id"] = result.get("task_id") or s["task_id"]
    status = result.get("status")

    if status == "paused" and result.get("form_token"):
        s["form_token"] = result["form_token"]
        s["form_def"] = dc.get_form(s["form_token"])
        acts = _actions(s["form_def"])
        if "render" in acts:               # 机位选择节点
            s["stage"] = "angle"
        else:                              # PRD 确认节点
            s["stage"] = "feedback"
            content = _clean(s["form_def"].get("form_content"))
            s["version"] += 1
            s["prd"] = content or "（工作流未返回 PRD 内容）"
            s["history"].append(s["prd"])
    elif status == "succeeded":
        s["image_urls"] = _extract_images(result.get("outputs") or {})
        s["stage"] = "done"
    else:
        s["error"] = _failure_message(status, result.get("outputs") or {})


def _failure_message(status, outputs):
    """从工作流输出里提取人话失败原因（如 archive_failed_error_message）。"""
    lines = []
    hint = {"partial-succeeded": "工作流部分节点执行失败",
            "failed": "工作流执行失败", "stopped": "运行被停止",
            "exception": "工作流异常"}.get(status, "工作流返回异常状态：%s" % status)
    lines.append(hint)
    msgs = []
    for k, v in outputs.items():
        lk = (k or "").lower()
        if ("error" in lk or "message" in lk or "fail" in lk) and v:
            msg = str(v).strip()
            if not msg or "{detail}" in msg or msg.lower() in (
                    "failed", "error", "success", "true", "false", "none"):
                continue
            if msg not in msgs:
                msgs.append(msg)
    msgs.sort(key=len, reverse=True)
    for m in msgs[:3]:
        lines.append("原因：%s" % m)
    lines.append("请检查后端渲染服务是否在线，或稍后重试。")
    return "\n\n".join(lines)


def start_flow(s):
    """① 输入完成 -> 上传图片 -> 启动 Dify 工作流。"""
    inputs = {
        "product_id": s["product_id"],
        "user_need": _compose_need(s),
    }
    if s["product_image"]:
        fid = dc.upload_file(
            s["product_image"],
            s.get("product_image_name") or "product.png",
            _user(),
            s.get("product_image_type"),
        )
        inputs["my_picture"] = {
            "transfer_method": "local_file", "upload_file_id": fid, "type": "image",
        }
    if s["reference_image"]:
        fid = dc.upload_file(
            s["reference_image"],
            s.get("reference_image_name") or "reference.png",
            _user(),
            s.get("reference_image_type"),
        )
        inputs["reference_picture"] = {
            "transfer_method": "local_file", "upload_file_id": fid, "type": "image",
        }
    apply_result(s, dc.start_workflow(inputs, _user()))


def submit_action(s, action, values=None):
    """提交人工节点表单并推进到下一阶段。"""
    dc.submit_form(s["form_token"], values or {}, action, _user())
    result = dc.resume_events(s["run_id"], _user(), last_action=action)
    apply_result(s, result)


def render_form_inputs(form_def, key_prefix, label_map=None):
    """按 Dify 表单定义渲染控件（用于机位选择页）。"""
    values = {}
    resolved = form_def.get("resolved_default_values") or {}
    for f in form_def.get("inputs", []):
        name = f.get("output_variable_name", "")
        ftype = f.get("type", "text")
        d = f.get("default")
        if isinstance(d, dict):
            dv = d.get("value") if d.get("type") == "constant" else resolved.get(name)
        else:
            dv = d
        key = key_prefix + name
        label = (label_map or {}).get(name, name)
        if ftype == "select":
            opts = (f.get("option_source") or {}).get("value") or []
            if opts:
                idx = opts.index(dv) if dv in opts else 0
                values[name] = st.selectbox(label, opts, index=idx, key=key)
        elif ftype == "paragraph":
            values[name] = st.text_area(label, value=dv or "", key=key)
        else:
            values[name] = st.text_input(label, value=dv or "", key=key)
    return values


# ---------------------------------------------------------------- 页面
st.set_page_config(page_title="AI E-commerce Creative Studio", page_icon="🎨", layout="wide")
st.title("AI E-commerce Creative Studio 🎨")
st.caption("用户输入 ➜ PRD 反馈确认 ➜ 图生 3D + Blender 渲染 ➜ 电商海报交付")

if "state" not in st.session_state:
    st.session_state.state = fresh_state()
s = st.session_state.state

if dc.MOCK:
    st.info("MOCK 演示模式：未连接真实工作流")
else:
    st.caption("● 已连接 Dify 工作流 · 上传的产品图将送入 Tripo 图生 3D + Blender 渲染")

if s["error"]:
    st.error(s["error"])
    if st.button("清除错误"):
        s["error"] = ""
        st.rerun()


# --- ① 用户输入（start 节点） ----------------------------------------
if s["stage"] == "input":
    st.subheader("① 用户输入")
    st.caption("请填写产品素材与需求描述，提交后进入 PRD 反馈环节。")

    product_id = st.text_input(
        "产品编号 product_id（选填）", value=s["product_id"], placeholder="product_001")
    need = st.text_area(
        "需求描述 user_need（必填）", value=s["need"], height=100,
        placeholder="例：帮我生成一张小黄鸭的红色背景电商海报，暖光，正面 45°")

    c1, c2 = st.columns(2)
    with c1:
        reference = st.file_uploader(
            "参考风格图 reference_picture（选填）", type=["png", "jpg", "jpeg"],
            key="reference_uploader")
        style = st.text_input(
            "场景风格补充", value=s["style"],
            placeholder="例：红色影棚 / 极简白 / 绿植阳光")
    with c2:
        my_picture = st.file_uploader(
            "产品素材图 my_picture（必填）", type=["png", "jpg", "jpeg"],
            key="product_uploader")
        shot = st.text_input(
            "机位补充", value=s["shot"], placeholder="例：正面 / 顶部俯拍 / 背面")

    lighting = st.text_input(
        "灯光补充（选填）", value=s["lighting"], placeholder="例：三点布光 / 暖色阳光")

    if st.button("提交需求，生成 PRD 草稿 ➜", type="primary", use_container_width=True):
        if not need.strip():
            st.warning("需求描述不能为空")
        elif my_picture is None:
            st.warning("请上传产品素材图")
        else:
            s.update(
                product_id=product_id.strip() or "product_001",
                need=need.strip(), style=style.strip(),
                shot=shot.strip(), lighting=lighting.strip(),
                product_image=my_picture.getvalue(),
                product_image_name=my_picture.name,
                product_image_type=my_picture.type,
                reference_image=(reference.getvalue() if reference else None),
                reference_image_name=(reference.name if reference else None),
                reference_image_type=(reference.type if reference else None),
            )
            with st.spinner("正在提交需求到 Dify，生成 PRD 草稿…"):
                try:
                    start_flow(s)
                except Exception as e:
                    s["error"] = str(e)
            st.rerun()


# --- ② PRD 反馈（human-input: approve / revise） ----------------------
elif s["stage"] == "feedback":
    st.subheader("② 用户反馈")
    st.markdown("## 商品视觉方案确认")
    st.caption("以下是工作流生成的视觉设计方案。")
    st.markdown("### 当前 PRD")
    st.code(s["prd"], language="text")

    with st.expander("📜 版本记录"):
        for i, text in enumerate(s["history"], start=1):
            st.markdown(f"**v{i}**")
            st.text(text)

    st.caption(
        "请检查商品特征、视觉风格、场景道具、灯光和构图。"
        "满意请确认方案；如需调整请填写修改意见后继续修改。")
    feedback = st.text_input("修改意见（提交 revise 时必填）",
                             placeholder="例：换成红色背景，机位改成顶部俯拍")
    c1, c2 = st.columns([1, 2])
    with c1:
        if st.button("继续修改（revise）", use_container_width=True):
            if not feedback.strip():
                st.warning("请先填写修改意见")
            else:
                with st.spinner("正在提交修改意见，工作流更新 PRD…"):
                    try:
                        submit_action(s, "revise", {"feedback": feedback.strip()})
                    except Exception as e:
                        s["error"] = str(e)
                st.rerun()
    with c2:
        if st.button("确认方案（approve）并继续 ➜", type="primary",
                     use_container_width=True):
            with st.spinner("方案已确认，正在生成机位选项…"):
                try:
                    submit_action(s, "approve", {"feedback": ""})
                except Exception as e:
                    s["error"] = str(e)
            st.rerun()


# --- ③ 机位选择（human-input: render） -------------------------------
elif s["stage"] == "angle":
    st.subheader("③ 机位选择")
    st.markdown("## 选择出片角度")
    st.caption("从工作流推荐的机位中选一个，开始真实渲染（Tripo 图生 3D + Blender）。")
    form_def = s["form_def"] or {}
    body = _clean(form_def.get("form_content"))
    if body:
        st.markdown(body)
    values = render_form_inputs(form_def, "angle_", {"selected_angle": "出片角度"})

    if st.button("🚀 开始渲染", type="primary", use_container_width=True):
        s["stage"] = "running"
        s["_angle_values"] = values
        st.rerun()


# --- ③ 系统处理（提交 render，等待工作流跑完） -----------------------
elif s["stage"] == "running":
    st.subheader("③ 系统处理中…")
    bar = st.progress(0)
    steps = [
        "提交机位选择到工作流",
        "Tripo 图生 3D（2D 图片 ➜ glb 模型）",
        "下载 glb 到渲染服务器",
        "Blender 取景、打光与 Cycles 渲染",
        "整理输出与下载链接",
    ]
    status = st.empty()
    for i, label in enumerate(steps, start=1):
        status.write(f"▸ {label}")
        bar.progress(int(i / len(steps) * 100))
    try:
        submit_action(s, "render", s.get("_angle_values") or {})
    except Exception as e:
        s["error"] = str(e)
        st.rerun()
    st.rerun()


# --- ④ 交付结果 ------------------------------------------------------
elif s["stage"] == "done":
    st.subheader("④ 生成完成")
    st.success("渲染任务成功！以下为工作流返回的真实渲染结果：")

    imgs = []
    for i, url in enumerate(s["image_urls"]):
        try:
            data = dc.fetch_image_bytes(url, label=url)
        except Exception as e:
            st.error("图片加载失败: %s (%s)" % (url, e))
            continue
        imgs.append((url, data))
        st.image(data, caption="渲染结果 %d" % (i + 1), use_container_width=True)

    if imgs:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for i, (url, data) in enumerate(imgs):
                name = url.rsplit("?", 1)[0].rsplit("/", 1)[-1] or ("render_%d.png" % i)
                if not name.lower().endswith(".png"):
                    name += ".png"
                zf.writestr(name, data)
        st.download_button("⬇️ 打包下载全部图片（ZIP）", buf.getvalue(),
                           file_name="renders.zip", mime="application/zip",
                           use_container_width=True)

    with st.expander("📄 确认版 PRD"):
        st.text(s["prd"])
    with st.expander("ℹ️ 任务详情"):
        st.json({"workflow_run_id": s["run_id"], "task_id": s["task_id"],
                 "product_id": s["product_id"], "images": len(s["image_urls"])})

    c1, c2 = st.columns(2)
    with c1:
        if st.button("🏠 返回首页", use_container_width=True):
            reset_state()
            st.rerun()
