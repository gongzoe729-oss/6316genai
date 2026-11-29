# -*- coding: utf-8 -*-
"""
API 适配层 —— AI E-commerce Creative Studio 前端

三个角色：
1. BackendClient   : 接口约定。app.py 只依赖这套方法，不关心后端是谁。
2. MockBackend     : 无 API 演示模式（中期 Demo 用，走本地缓存图）。
3. DifyWorkflowClient : 真实后端（Dify workflow API）。联调完成后填 TODO 即可切换。

切换方式（app.py 顶部）：
    BACKEND = MockBackend()            # 现在
    BACKEND = DifyWorkflowClient(...)  # 联调后

约定与 Dify 工作流 test1.ifpkg 的节点一一对应：
- generate_prd / revise_prd   -> "初版prd建议生成" + "PRD修改确认循环"(human-input 循环节点)
- confirm_prd                 -> "确认PRD" 分支，之后进入
- "提交 Tripo 图生 3D" -> "查询 Tripo(最多30次)" -> "Blender MCP 渲染"
- get_result                  -> "最终作品输出（单图）" 端点的 6 个输出变量：
    confirmed_prd / model_url / tripo_task_id /
    render_status / render_url / error_message
- 各失败分支（Tripo未成功 / GLB下载失败 / PRD不符合限制 / PRD未确认）
  统一映射为 status != "success" + error_message。
"""
import time
from typing import Optional


class Job:
    """一次生成任务的会话状态。挂在 st.session_state 上。"""

    def __init__(self, user_need: str, product_id: str = "", scene_style: str = "",
                 shot: str = "", lighting: str = ""):
        self.user_need = user_need
        self.product_id = product_id or "product_001"
        self.scene_style: str = scene_style
        self.shot: str = shot               # 机位（如：正面 / 左前45° / 顶部俯拍）
        self.lighting: str = lighting       # 灯光（如：三点布光 / 暖光 / 冷光）
        self.prd: str = ""                # 当前 PRD 草稿
        self.prd_version: int = 0
        self.prd_history: list = []       # 每轮草稿全文（v1, v2, ...），多轮修改可视化
        # 「交付需求识别」节点输出的待确认项（中文短句），前端逐条勾选
        self.needs_confirmation: list = []
        self.stage: str = "input"         # input / prd_review / running / done
        self.status: str = "pending"      # pending / success / failed / unconfirmed
        self.message: str = ""
        self.error_message: str = ""
        # 任务标识（Tripo 服务 openapi.json 的 JobResponse 同名字段）
        self.job_id: str = ""             # 本地业务任务编号（用于持续查询/任务恢复）
        self.asset_id: str = ""           # 归档资产编号（版本/批准/复用/刷新下载链接）
        self.progress: float = 0.0        # 0~100，来自 JobResponse.progress
        # 结果字段（与 Dify 端点输出变量同名，方便联调对账）
        self.confirmed_prd: str = ""
        self.model_url: str = ""
        self.tripo_task_id: str = ""
        self.render_status: str = ""
        self.render_url: str = ""
        # 后期功能预留：多图/视频输出用列表而非单值
        self.outputs: list = []           # [{type: image|video, url, caption}]


class BackendClient:
    """接口约定：后端必须实现的五个动作。"""

    def generate_prd(self, job: Job, product_image, reference_image=None) -> str:
        raise NotImplementedError

    def revise_prd(self, job: Job, feedback: str) -> str:
        raise NotImplementedError

    def confirm_prd(self, job: Job) -> None:
        raise NotImplementedError

    def poll_status(self, job: Job) -> None:
        """轮询一次任务进度，更新 job.stage / job.status / job.message。"""
        raise NotImplementedError

    def get_result(self, job: Job) -> Job:
        """任务完成后取结果，填充 job 的结果字段。"""
        raise NotImplementedError

    def resume_job(self, job_id: str) -> Job:
        """任务恢复：手机切屏/刷新丢会话后，用 job_id 找回任务状态。

        映射 Tripo 服务 GET /v1/tripo/jobs/{job_id}（JobResponse）。
        返回的 Job 按 status 落到对应 stage：
          success            -> stage=done（随后调 get_result 取结果）
          queued/running     -> stage=running（继续轮询）
          failed/timeout     -> stage=done, status=failed（展示 error_message）
        """
        raise NotImplementedError

    def refresh_download_link(self, job: Job) -> str:
        """model_url 是短期签名链接，过期后刷新。
        映射 Tripo 服务 POST /v1/tripo/assets/{asset_id}/download-link。"""
        raise NotImplementedError


# ----------------------------------------------------------------------
# Mock 后端：当前演示模式（不依赖任何 API）
# ----------------------------------------------------------------------
IMAGE_DB = {
    "product_001": {
        "clean_studio": "assets/p1_clean.png",
        "luxury": "assets/p1_luxury.png",
        "botanical": "assets/p1_botanical.png",
    },
    "product_002": {
        "clean_studio": "assets/p2_clean.png",
        "luxury": "assets/p2_luxury.png",
        "botanical": "assets/p2_botanical.png",
    },
    "product_003": {
        "clean_studio": "assets/p3_clean.png",
        "luxury": "assets/p3_luxury.png",
        "botanical": "assets/p3_botanical.png",
    },
}


def _guess_style(user_need: str) -> str:
    text = (user_need or "").lower()
    if "luxury" in text or "奢华" in text or "高级" in text:
        return "luxury"
    if "botanical" in text or "植物" in text or "绿植" in text:
        return "botanical"
    return "clean_studio"


_SHOT_KEYWORDS = ("正面", "侧面", "左前", "右前", "俯拍", "顶部", "背面", "45")


def _extract_needs_confirmation(user_need: str) -> list:
    """模拟工作流「交付需求识别」节点的 needs_confirmation 输出。

    真实节点提示词规则：
    - 视频需求 -> "当前仅支持图片，不支持视频"
    - 多个视角 -> 只保留第一个，提示确认保留哪个
    """
    items = []
    text = user_need or ""
    if "视频" in text or "video" in text.lower() or "mp4" in text.lower():
        items.append("当前仅支持图片，不支持视频")
    shots = [kw for kw in _SHOT_KEYWORDS if kw in text]
    if len(shots) > 1:
        items.append(f"当前一次仅支持一个视角，已保留「{shots[0]}」，请确认或修改")
    return items


def _extract_shot(user_need: str) -> str:
    for kw in _SHOT_KEYWORDS:
        if kw in (user_need or ""):
            return kw
    return "正面 45°"


def _effective_shot(job) -> str:
    """机位优先级：用户显式填写 > 从需求文本提取 > 默认。"""
    return getattr(job, "shot", "") or _extract_shot(getattr(job, "user_need", ""))


def _effective_lighting(job) -> str:
    """灯光优先级：用户显式填写 > 默认三点布光。"""
    return getattr(job, "lighting", "") or "三点布光 + 环境光"


class MockBackend(BackendClient):

    def generate_prd(self, job, product_image, reference_image=None):
        job.prd_version += 1
        # 场景风格：优先用用户显式填写，否则从需求文本推断
        style = job.scene_style or _guess_style(job.user_need)
        job.needs_confirmation = _extract_needs_confirmation(job.user_need)
        job.prd = (
            f"【PRD v{job.prd_version}】\n"
            f"- 产品: {job.product_id}\n"
            f"- 需求描述: {job.user_need}\n"
            f"- 场景风格: {style}\n"
            f"- 机位: {_effective_shot(job)}（单图 MVP 限制：单机位单视角）\n"
            f"- 灯光: {_effective_lighting(job)}\n"
            f"- 输出: 1 张 1024x1024 电商海报"
        )
        job.prd_history = [job.prd]
        job.stage = "prd_review"
        return job.prd

    def revise_prd(self, job, feedback):
        job.prd_version += 1
        job.prd = (
            f"【PRD v{job.prd_version}】\n"
            f"- 产品: {job.product_id}\n"
            f"- 需求描述: {job.user_need}\n"
            f"- 场景风格: {job.scene_style or _guess_style(job.user_need)}\n"
            f"- 机位: {_effective_shot(job)}（单图 MVP 限制：单机位单视角）\n"
            f"- 灯光: {_effective_lighting(job)}\n"
            f"- 输出: 1 张 1024x1024 电商海报\n"
            f"- 修订(v{job.prd_version}): {feedback}"
        )
        job.prd_history.append(job.prd)
        job.needs_confirmation = _extract_needs_confirmation(
            job.user_need + " " + feedback)
        return job.prd

    def confirm_prd(self, job):
        job.stage = "running"
        job.status = "running"
        job.needs_confirmation = []
        job.confirmed_prd = job.prd
        job.job_id = job.job_id or "MOCK-JOB-0001"
        job.progress = 0.0
        job.message = "已确认 PRD，提交渲染任务"

    def poll_status(self, job):
        # Mock 渐进式推进，演示自动轮询；真实后端在此查
        # GET /v1/tripo/jobs/{job_id} 更新 progress/status
        if job.stage == "running":
            job.progress = min(100.0, job.progress + 25.0)
            job.message = f"生成中… {job.progress:.0f}%"
            if job.progress >= 100.0:
                job.status = "success"
                job.render_status = "success"
                job.stage = "done"
                job.message = "渲染完成（Mock）"

    def resume_job(self, job_id):
        # Mock：任何 job_id 都恢复为一个已完成的任务
        job = Job(user_need="(恢复的历史任务)", product_id="product_001")
        job.job_id = job_id
        job.tripo_task_id = "MOCK-TASK-RECOVERED"
        job.progress = 100.0
        job.status = "success"
        job.render_status = "success"
        job.stage = "done"
        job.prd = job.confirmed_prd = "【恢复的 PRD】（Mock）"
        job.prd_history = [job.prd]
        self.get_result(job)
        return job

    def refresh_download_link(self, job):
        # Mock：链接不过期，原样返回
        return job.model_url

    def get_result(self, job):
        style = _guess_style(job.scene_style + " " + job.user_need)
        image_path = IMAGE_DB.get(job.product_id, {}).get(style, "assets/p1_clean.png")
        job.render_url = image_path
        job.model_url = "mock://asset/" + job.product_id + ".glb"
        job.tripo_task_id = "MOCK-TASK-0001"
        job.outputs = [
            {"type": "image", "url": image_path,
             "caption": f"AI Blender 渲染结果 ({job.scene_style or style})"}
        ]
        return job


# ----------------------------------------------------------------------
# Tripo 适配服务直连客户端（task recovery / 轮询 / 刷新签名链接）
# ----------------------------------------------------------------------
class TripoServiceClient:
    """对接 tripo-group-handoff 的适配服务（openapi.json）。

    部署完成后即可独立用于「任务恢复」和「进度查询」，
    不依赖 Dify PRD 循环架构的结论。

    base_url 例：https://<服务域名或IP:端口>
    token    ：团队访问令牌（HTTPBearer），从服务器负责人处私下获取。
    """

    def __init__(self, base_url: str, token: str, timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _headers(self):
        return {"Authorization": f"Bearer {self.token}"}

    def health(self) -> bool:
        import requests
        try:
            r = requests.get(f"{self.base_url}/healthz", timeout=self.timeout)
            return r.status_code == 200
        except Exception:
            return False

    def get_job(self, job_id: str) -> dict:
        """GET /v1/tripo/jobs/{job_id} -> JobResponse
        {job_id, status: queued|running|success|failed|timeout,
         model_url, task_id, error_message, asset_id, progress}
        """
        import requests
        r = requests.get(f"{self.base_url}/v1/tripo/jobs/{job_id}",
                         headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def download_link(self, asset_id: str) -> dict:
        """POST /v1/tripo/assets/{asset_id}/download-link -> 新签名 URL"""
        import requests
        r = requests.post(
            f"{self.base_url}/v1/tripo/assets/{asset_id}/download-link",
            headers=self._headers(), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def to_job(self, data: dict, template: "Job | None" = None) -> "Job":
        """JobResponse -> 前端 Job 状态机。"""
        job = template or Job(user_need="(恢复的任务)")
        job.job_id = data.get("job_id", "")
        job.tripo_task_id = data.get("task_id", "")
        job.model_url = data.get("model_url", "")
        job.asset_id = data.get("asset_id", "")
        job.error_message = data.get("error_message", "")
        job.progress = float(data.get("progress") or 0.0)
        status = data.get("status", "")
        if status == "success":
            job.status = "success"
            job.stage = "done"
        elif status in ("queued", "running"):
            job.status = "running"
            job.stage = "running"
            job.message = f"任务 {status}，进度 {job.progress:.0f}%"
        else:  # failed / timeout
            job.status = "failed"
            job.stage = "done"
        return job


# ----------------------------------------------------------------------
# 真实后端：Dify workflow API（联调后启用）
# ----------------------------------------------------------------------
class DifyWorkflowClient(BackendClient):
    """
    对接 Dify workflow (app.mode == "workflow")。

    ⚠️ 联调前必须和后端(Sun Yuchen / 曾碧君)对齐的一个架构问题：
    PRD 确认循环在 Dify 里是 human-input 节点("循环审核PRD")。
    需要确认 Dify 的 API 是否支持「中断 -> 外部提交用户输入 -> 恢复运行」。
    - 支持: 本类按 interrupt/continue 语义实现即可；
    - 不支持: 建议把工作流拆成两个 Dify app：
        app A = PRD 生成+循环确认（直接用 Dify 自带对话界面，或纯 API 出 PRD）
        app B = 提交 Tripo + Blender 渲染（纯 workflow，一次跑完）
      前端先调 A 拿 confirmed_prd，再调 B。下方 TODO 已按此留好结构。

    前端多轮修改交互与工作流节点的映射：
    ─ app.py 交互            ─ Dify 节点
      输入表单提交        ->  start 节点 4 变量（product_id / user_need /
                             reference_picture / my_picture）
      generate_prd()      ->  "初版prd建议生成"(LLM) + "交付需求识别"(LLM)
                             返回：PRD 文本 + 交付需求 JSON：
                             { output_type: "image",
                               image_request: {count:1, shot, aspect_ratio},
                               needs_confirmation: ["...", "..."] }
                             -> job.prd / job.needs_confirmation
      ✏️ 继续修改（每轮） ->  "PRD修改确认循环" loop 节点的一次迭代：
                             "循环审核PRD"(human-input) 读用户反馈 ->
                             "循环修订PRD"(LLM) 出 v+1 -> "更新当前PRD"(assigner)
                             -> "PRD审核结果判断"(if-else) 决定继续循环或退出
      ✅ 确认方案          ->  "确认PRD" 分支 -> 提交 Tripo
    """

    def __init__(self, base_url: str, api_key: str, timeout: int = 60,
                 tripo_service: "TripoServiceClient | None" = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        # 可选：配了 TripoServiceClient 后，轮询/恢复/刷新链接直接走适配服务
        self.tripo = tripo_service

    # ---- 底层请求 ----------------------------------------------------
    def _run_workflow(self, inputs: dict, blocking: bool = True) -> dict:
        """POST {base_url}/v1/workflows/run
        inputs 键名必须与 Dify start 节点变量一致：
        product_id / user_need / reference_picture / my_picture
        图片先走 POST /v1/files/upload 拿 upload_file_id 再传入。
        """
        import requests
        url = f"{self.base_url}/v1/workflows/run"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        payload = {
            "inputs": inputs,
            "response_mode": "blocking" if blocking else "streaming",
        }
        resp = requests.post(url, json=payload, headers=headers, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def _upload_file(self, file_bytes: bytes, filename: str, user: str = "front-end") -> str:
        """POST /v1/files/upload -> upload_file_id"""
        import requests
        url = f"{self.base_url}/v1/files/upload"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        files = {"file": (filename, file_bytes)}
        data = {"user": user}
        resp = requests.post(url, files=files, data=data, headers=headers, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()["id"]

    # ---- 五个动作 ----------------------------------------------------
    def generate_prd(self, job, product_image, reference_image=None):
        # TODO(联调): 调 PRD 生成 app（见类注释的拆分方案）。
        # 1. 图片经 _upload_file 上传后以 upload_file_id 传入 inputs：
        #    product_id / user_need / my_picture(必填) / reference_picture(选填)
        #    另把 job.scene_style 拼进 user_need 或加为 start 变量。
        # 2. 解析"交付需求识别"节点的 JSON：
        #    job.needs_confirmation = result["needs_confirmation"]
        #    PRD 文本 -> job.prd；job.prd_history = [job.prd]
        raise NotImplementedError("等待后端 API 就绪")

    def revise_prd(self, job, feedback):
        # TODO(联调): 对应"PRD修改确认循环"的一轮迭代（human-input 反馈
        # -> 循环修订PRD -> 更新当前PRD）。新草稿追加进 job.prd_history；
        # 若本轮又触发"交付需求识别"，同步刷新 job.needs_confirmation。
        raise NotImplementedError("等待后端 API 就绪")

    def confirm_prd(self, job):
        job.stage = "running"

    def poll_status(self, job):
        # TODO(联调): 优先用 job_id 查 Tripo 适配服务（self.tripo.get_job），
        # 同步 progress/status；Dify 停止轮询(30x8s)后服务端任务仍在跑，
        # 必须按 job_id 继续查而不是重新提交。
        if self.tripo and job.job_id:
            data = self.tripo.get_job(job.job_id)
            self.tripo.to_job(data, template=job)
            return
        raise NotImplementedError("等待后端 API 就绪")

    def get_result(self, job):
        # 最终输出变量名（与 ifpkg "最终作品输出（单图）"端点一致）：
        # confirmed_prd / model_url / tripo_task_id /
        # render_status / render_url / error_message
        # outputs 列表按 render_url 填充；model_url 是签名链接（短期有效）。
        raise NotImplementedError("等待后端 API 就绪")

    def resume_job(self, job_id):
        if self.tripo:
            return self.tripo.to_job(self.tripo.get_job(job_id))
        raise NotImplementedError("需要配置 TripoServiceClient")

    def refresh_download_link(self, job):
        if self.tripo and job.asset_id:
            data = self.tripo.download_link(job.asset_id)
            # DownloadResponse 的具体字段名以服务端为准（url/model_url）
            job.model_url = data.get("model_url") or data.get("url") or job.model_url
            return job.model_url
        raise NotImplementedError("需要配置 TripoServiceClient")
