import asyncio
import csv
import json
import os
import re
import requests
import logging
from enum import Enum, auto
from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from playwright.async_api import async_playwright

load_dotenv()
api_key = os.getenv("GOOGLE_API_KEY", "").strip("= \t\n\r\"'")

# ==========================================
# 1. Harness 基础组件：状态与上下文
# ==========================================
class AgentState(Enum):
    INIT = auto()         # 初始化
    PHY_LOAD = auto()     # 物理加载与网络嗅探
    PERCEIVE = auto()     # 智能感知环境 (最大页码)
    EXECUTE_STEP = auto() # 执行单页抓取任务
    TERMINATED = auto()   # 优雅终止

# 语言映射配置表
LANG_CONFIG = {
    "zh-CN": {
        "locale": "zh-CN",
        "accept_lang": "zh-CN,zh;q=0.9,en;q=0.8",
        "def_lang": "zh-CN"
    },
    "en-US": {
        "locale": "en-US",
        "accept_lang": "en-US,en;q=0.9",
        "def_lang": "en-US"
    }
}

@dataclass
class HarnessContext:
    """Agent 全局状态管道 (Context Machine)"""
    target_url: str
    csv_filename: str = "harness_scraped_data.csv"
    current_page: int = 1
    max_pages: int = 1
    state: AgentState = AgentState.INIT
    intercepted_api: Dict[str, Any] = field(default_factory=lambda: {"url": None, "headers": None})
    captured_data: List[Dict[str, str]] = field(default_factory=list)
    use_api_mode: bool = False
    language: str = "zh-CN"  # 🎯 新增语言字段：支持 "zh-CN" 或 "en-US"

# ==========================================
# 2. 核心 LLM 原生网关 (取代 LangChain)
# ==========================================
class GeminiGateway:
    """零依赖原生 Gemini REST API 调度器，强约束 JSON 输出"""
    def __init__(self, api_key: str):
        self.api_key = api_key
        # 推荐使用稳定且极速的标准模型，若需要可切为 gemini-3.1-flash-lite
        self.endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent?key={self.api_key}"

    def generate_json(self, prompt: str) -> Dict[str, Any]:
        """通过 System Instruction 强约束返回标准 JSON"""
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.0,
                "response_mime_type": "application/json"
            }
        }
        try:
            res = requests.post(self.endpoint, json=payload, timeout=30)
            if res.status_code == 200:
                result_text = res.json()['candidates'][0]['content']['parts'][0]['text']
                return json.loads(result_text)
            else:
                print(f"⚠️ [Gemini Gateway] 状态码异常: {res.status_code}")
        except Exception as e:
            print(f"❌ [Gemini Gateway] 请求失败: {e}")
        return {}

# ==========================================
# 3. 自研 Harness 执行引擎 (Core Engine)
# ==========================================
class ScraperHarnessEngine:
    def __init__(self, context: HarnessContext):
        self.ctx = context
        self.llm_gateway = GeminiGateway(api_key)
        self._init_csv_storage()

    def _init_csv_storage(self):
        try:
            with open(self.ctx.csv_filename, mode='w', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                writer.writerow(["页码", "商品名称", "商品价格"])
        except PermissionError:
            print(f"❌ [Harness 致命拦截] 目标文件 '{self.ctx.csv_filename}' 被占用，请关闭后重试！")
            raise SystemExit

    def persist_to_csv(self, page_num: int, name: str, price: str):
        with open(self.ctx.csv_filename, mode='a', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            writer.writerow([page_num, name, price])

    # -------------------------------------------------------------
    # Harness 动作：API 嗅探与验证
    # -------------------------------------------------------------
    async def _on_network_response(self, response):
        url = response.url
        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            url_lower = url.lower()
            if ("goods" in url_lower or "prod" in url_lower) and not any(b in url_lower for b in ["ads", "footer", "cart"]):
                if not self.ctx.intercepted_api["url"]:
                    self.ctx.intercepted_api["url"] = url
                    self.ctx.intercepted_api["headers"] = await response.request.all_headers()
                    print(f"🎯 [Harness-Sniffer] 拦截原生数据 API: {url}")

    def probe_api_direct(self, page_num: int) -> Optional[List[Dict]]:
        if not self.ctx.intercepted_api["url"] or "page=" not in self.ctx.intercepted_api["url"]:
            return None
        target_api_url = re.sub(r'page=\d+', f'page={page_num}', self.ctx.intercepted_api["url"])
        try:
            res = requests.get(target_api_url, headers=self.ctx.intercepted_api["headers"], timeout=6)
            if res.status_code == 200:
                data = res.json()
                items = data.get("data", {}).get("list", []) if isinstance(data.get("data"), dict) else data.get("data", [])
                if isinstance(items, list) and len(items) > 0:
                    return items
        except Exception:
            pass
        return None

    # -------------------------------------------------------------
    # Harness 主运行闭环 (Main Lifecycle Event Loop)
    # -------------------------------------------------------------
    async def execute(self):
        print(f"⚙️ [Harness 启动] 开始调度任务: {self.ctx.target_url}")

        # 1. 安全获取当前配置，兜底使用 zh-CN
        lang_info = LANG_CONFIG.get(self.ctx.language, LANG_CONFIG["zh-CN"])
        target_lang = lang_info["locale"]
        
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            # 🎯 动态配置浏览器语言与请求头
            # context = await browser.new_context(
            #     locale="zh-CN", 
            #     viewport={'width': 1920, 'height': 1080}
            # )
            context = await browser.new_context(
                locale=target_lang,
                viewport={'width': 1920, 'height': 1080}
            )
            page = await context.new_page()

            # 注册API 网络底层 Hook
            page.on("response", self._on_network_response)

            # ---------------------------------------------------------
            # 状态 1: PHY_LOAD (物理加载 ➔ 写入 LocalStorage ➔ 重载)
            # ---------------------------------------------------------
            self.ctx.state = AgentState.PHY_LOAD
            print(f"🌐 [Harness State: PHY_LOAD] 物理渲染页面中...正在精准写入语言参数: {target_lang}")

            # 1. 加载页面（使用 commit 防止长超时卡死，commit代表刚收到响应头，documentloaded代表HTML和DOM构建完成）
            try:
                await page.goto(self.ctx.target_url, wait_until="commit", timeout=15000)
                await page.wait_for_timeout(1000) # 给前端 JS 挂载默认配置留出 1 秒
            except Exception as e:
                print(f"⚠️ 页面首次打开提醒: {e}")

            # 2. 注入动态 LocalStorage（绝不修改或破坏 init 对象）
            await page.evaluate("""(lang) => {
                localStorage.setItem('language', lang);
                sessionStorage.setItem('language', lang);
                localStorage.setItem('lang', lang);
            }""", target_lang)

            # 3. 必须重新加载，让 Vue 重新读取 LocalStorage 渲染中文！
            await page.reload(wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)

            # ---------------------------------------------------------
            # 状态 2: PERCEIVE (通过 LLM 原生 Gateway 解析页码)
            # ---------------------------------------------------------
            self.ctx.state = AgentState.PERCEIVE
            print("🔍 [Harness State: PERCEIVE] 收集底部分页器元数据...")
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await page.wait_for_timeout(1000)

            pagination_html = await page.evaluate("""() => {
                const pagers = document.querySelectorAll('.el-pager, .ant-pagination, .pagination, [class*="page"], footer');
                return pagers.length > 0 ? Array.from(pagers).map(p => p.outerHTML).join('\\n') : document.body.innerText.slice(-2000);
            }""")

            perceive_prompt = f"""
            分析网页底部的 HTML，识别出展示的最大页码数字。
            必须严格输出以下 JSON 格式：{{"max_page": 数字}}
            如果找不到，输出 {{"max_page": 1}}
            
            HTML 结构如下：
            {pagination_html}
            """
            perceive_res = self.llm_gateway.generate_json(perceive_prompt)
            self.ctx.max_pages = perceive_res.get("max_page", 1)
            print(f"🎯 [Harness 感知完成] 判定目标总页数: 【{self.ctx.max_pages}】 页")

            # ---------------------------------------------------------
            # 状态 3: EXECUTE_STEP (单页抓取与策略变轨)
            # ---------------------------------------------------------
            self.ctx.state = AgentState.EXECUTE_STEP

            while self.ctx.current_page <= self.ctx.max_pages:
                page_num = self.ctx.current_page
                print(f"\n🔄 === [Harness Loop] 正在调度第 {page_num} / {self.ctx.max_pages} 页 ===")

                # 策略 A: 尝试 API 直连探路 (变轨机制)
                api_items = self.probe_api_direct(page_num) if page_num > 1 else None
                if api_items:
                    count = 0
                    for item in api_items:
                        name = item.get("goods_name") or item.get("title") or item.get("name")
                        price = item.get("price") or item.get("shop_price")
                        if name:
                            self.persist_to_csv(page_num, name, price)
                            count += 1
                    print(f"🚀 [Harness API 通道] 第 {page_num} 页通过直连 API 秒级落盘 {count} 条数据！")
                    self.ctx.current_page += 1
                    await asyncio.sleep(0.3)
                    continue

                # 策略 B: DOM 点击与文本提取降级处理
                if page_num > 1:
                    print(f"🌐 [Harness DOM 通道] 执行 UI 页面点击降级...")
                    btn = page.locator(f"//li[contains(@class, 'number') and text()='{page_num}'] | //button[text()='{page_num}']").first
                    if await btn.is_visible():
                        await btn.click()
                        await page.wait_for_timeout(2000)
                    else:
                        print(f"🛑 [Harness 中断] 无法定位到第 {page_num} 页的翻页按钮，提前终止循环。")
                        break

                # 提取 Main Content HTML 并用 LLM 原生 Gateway 强约束清洗
                html = await page.content()
                soup = BeautifulSoup(html, 'html.parser')
                for el in soup(["script", "style", "svg", "header", "footer", "nav"]):
                    el.decompose()
                
                clean_text = soup.get_text(separator=' ', strip=True)

                clean_prompt = f"""
                请从以下网页文本中提取所有的商品名称和价格。
                必须严格按照以下 JSON 格式输出：
                {{
                   "products": [
                      {{"name": "商品1", "price": "10.5元"}},
                      {{"name": "商品2", "price": "20元"}}
                   ]
                }}
                
                脱水网页文本：
                {clean_text}
                """
                
                clean_res = self.llm_gateway.generate_json(clean_prompt)
                products = clean_res.get("products", [])
                
                count = 0
                for item in products:
                    n, p = item.get("name"), item.get("price", "未知")
                    if n:
                        self.persist_to_csv(page_num, n, p)
                        count += 1
                print(f"💾 [Harness DOM 通道] 第 {page_num} 页通过 LLM 清洗成功落地 {count} 条数据")

                self.ctx.current_page += 1
                await asyncio.sleep(1.0)

            await browser.close()
            self.ctx.state = AgentState.TERMINATED

        print(f"\n🎉 [Harness 调度完成] 全部任务优雅闭环，数据已存储至: {self.ctx.csv_filename}")

# ==========================================
# 4. 测试运行
# ==========================================
if __name__ == "__main__":
    url = "https://www.timesgrocery.cn/classifyprod/408?prod=1&title=Produce"
    
    # 1. 实例化 Harness Context 上下文
    context = HarnessContext(
        target_url=url,
        csv_filename="harness_custom_result.csv"
    )
    
    # 2. 传入 Engine 并启动
    engine = ScraperHarnessEngine(context)
    asyncio.run(engine.execute())


# 保持你原来的 HarnessContext 和 ScraperHarnessEngine 不变，增加定时任务方法

def run_harness_job(target_url: str, language: str, output_csv: str):
    """
    供后台定时任务（APScheduler）直接调用的独立函数
    """
    print(f"⏰ [定时任务触发] 目标: {target_url} | 语言: {language} | 输出: {output_csv}")
    
    # 实例化 Context 和 Engine
    ctx = HarnessContext(
        target_url=target_url,
        language=language,
        csv_filename=output_csv
    )
    engine = ScraperHarnessEngine(ctx)
    
    # 在独立事件循环中运行 async 逻辑
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(engine.execute())
        loop.close()
        print(f"✅ [定时任务完成] 数据已存入 {output_csv}")
    except Exception as e:
        print(f"❌ [定时任务失败] 错误信息: {e}")