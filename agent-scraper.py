import asyncio
import csv
import os
import re
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from playwright.async_api import async_playwright
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.prompts import ChatPromptTemplate

load_dotenv()

# 读取并脱水清洗 API Key
raw_api_key = os.getenv("GOOGLE_API_KEY", "")
api_key = raw_api_key.strip("= \t\n\r\"'")


# ==========================================
# 1. 定义 Pydantic 数据模型 (约束 LLM 必须返回纯整数)
# ==========================================
class PageInfo(BaseModel):
    max_page: int = Field(description="页面底部分页器中显示的最大页码数字。如果找不到分页器，返回 1")

# ==========================================
# 2. AI 智能识别最大页码的核心函数
# ==========================================
async def detect_max_page_with_ai(page, llm) -> int:
    """滚动到底部，提取分页器 DOM，让 AI 智能识别最大的页码数"""
    print("🔍 [AI 感知] 正在滚动到页面底部定位分页器...")
    
    # 滚到底部，确保动态渲染的分页器加载
    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    await page.wait_for_timeout(1500)

    # 提取底部的 HTML 碎片或包含分页器的元素
    pagination_html = await page.evaluate("""() => {
        // 匹配常见的 Element-UI / Ant-Design / 通用分页 CSS 类名
        const pagers = document.querySelectorAll('.el-pager, .ant-pagination, .pagination, [class*="page"], [class*="pager"], footer');
        if (pagers.length > 0) {
            return Array.from(pagers).map(p => p.outerHTML).join('\\n');
        }
        // 如果没找到专有 CSS，直接提取页面底部 2000 个字符的文本
        return document.body.innerText.slice(-2000);
    }""")

    print("🤖 [AI 解析] 正在将分页器结构提交给 Gemini 智能推导...")

    # 使用 with_structured_output 强制输出包含 max_page 属性的 Python 对象
    structured_llm = llm.with_structured_output(PageInfo)
    
    prompt = f"""
    以下是从网页底部提取到的 HTML 结构或文本片段：
    --------------------------------------------------
    {pagination_html}
    --------------------------------------------------
    请识别这个分页器中可点击或展示的**最大的数字页码**是多少。
    例如：如果有 1, 2, 3 ... 17，最大页码就是 17。
    如果没看到明显的数字页码，请返回 1。
    """

    try:
        result: PageInfo = structured_llm.invoke(prompt)
        max_num = result.max_page
        print(f"🎯 [AI 识别成功] 自动识别到该页面最大页码为: 【{max_num}】 页！")
        return max_num
    except Exception as e:
        print(f"⚠️ AI 提取页码失败: {e}，默认降级按照 1 页处理。")
        return 1
    

class HybridWebAgent:
    def __init__(self, csv_filename="times_grocery_hybrid.csv"):
        self.csv_filename = csv_filename
        self.intercepted_api = {
            "url": None,
            "headers": None
        }
        # 初始化 LLM
        self.llm = ChatGoogleGenerativeAI(
            model="gemini-3.1-flash-lite",
            api_key=api_key,
            temperature=0
        )
        self._init_csv()

    def _init_csv(self):
        """初始化写入 CSV 文件头"""
        try:
            with open(self.csv_filename, mode='w', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                writer.writerow(["页码", "商品名称", "商品价格"])
        except Exception as e:
            print(f"\n❌ [初始化错误] 创建 CSV 文件失败: {e}\n")
            raise SystemExit

    def _append_to_csv(self, page_num, name, price):
        """写入单条记录到 CSV"""
        try:
            with open(self.csv_filename, mode='a', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                writer.writerow([page_num, name, price])
        except Exception as e:
            print(f"❌ 写入 CSV 失败: {e}")
            raise SystemExit

    def parse_text_and_save(self, page_num, raw_text):
        """利用 LLM 将 DOM 清洗文本转换为结构化数据并落盘"""
        prompt = ChatPromptTemplate.from_template("""
        你是一个专业的数据清洗 Agent。请从以下脱水文本中提取所有商品名称和价格：
        {web_text}
        
        严格要求：
        1. 每行格式必须为：商品名称|商品价格
        2. 不要包含任何 Markdown 格式符号（不要用 ```），不要写表头。
        3. 示例：有机西红柿|12.8元
        """)
        chain = prompt | self.llm
        try:
            res = chain.invoke({"web_text": raw_text})
            
            # 🎯 修复 1：安全处理 res.content，防止返回的是 list 类型
            content_str = ""
            if isinstance(res.content, list):
                # 如果是 list，将里面的文本块拼接为完整的 str
                content_str = "".join([str(item.get("text", item) if isinstance(item, dict) else item) for item in res.content])
            else:
                content_str = str(res.content)

            lines = content_str.strip().split('\n')
            count = 0
            for line in lines:
                if '|' in line:
                    parts = line.split('|')
                    name = parts[0].strip()
                    price = parts[1].strip() if len(parts) > 1 else "未知"
                    if name and name != "商品名称":
                        self._append_to_csv(page_num, name, price)
                        count += 1
            print(f"💾 [DOM 解析成功] 第 {page_num} 页提取到 {count} 条商品数据落盘 CSV。")
        except Exception as e:
            print(f"❌ LLM 解析第 {page_num} 页失败: {e}")

    async def _handle_response(self, response):
        """【API 嗅探器】：精确定位原生商品数据接口"""
        url = response.url
        content_type = response.headers.get("content-type", "")
        
        # 🎯 修复 2：更加精准的 API 识别逻辑（排除 ads/footer 等广告干扰）
        if "application/json" in content_type:
            url_lower = url.lower()
            # 必须包含 goods，且排除广告相关接口
            if ("goods" in url_lower or "prod" in url_lower) and not any(black in url_lower for black in ["ads", "footer", "cart", "recommend"]):
                if not self.intercepted_api["url"]:
                    self.intercepted_api["url"] = url
                    self.intercepted_api["headers"] = await response.request.all_headers()
                    print(f"🎯 [API 嗅探器] 精准捕获商品原生接口: {url}")

    async def run_hybrid_scrape(self, url: str, max_pages: int = None):
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(locale="zh-CN", viewport={'width': 1920, 'height': 1080})
            page = await context.new_page()

            # 挂载 API 嗅探器
            page.on("response", self._handle_response)

            print(f"🌐 正在加载初始页面: {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)

            # 强行注入中文 LocalStorage
            await page.evaluate("""() => {
                localStorage.setItem('language', 'zh-CN');
                sessionStorage.setItem('language', 'zh-CN');
            }""")
            await page.reload(wait_until="domcontentloaded")
            await page.wait_for_timeout(1500)

            # 🎯 如果没有手动写死 max_pages，就让 AI 自动检测并动态赋值！
            if max_pages is None:
                max_pages = await detect_max_page_with_ai(page, self.llm)

            print(f"🚀 [全自动巡航] 确认最终运行最大页数为: {max_pages} 页")

            current_page = 1
            ui_pagination_success = True

            while current_page <= max_pages:
                print(f"\n🔄 === 开始处理第 {current_page} 页 ===")

                # 如果不是第一页，执行点击翻页
                if current_page > 1:
                    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    await page.wait_for_timeout(500)

                    clicked = False
                    # 1. 尝试找数字按钮 (如 '2', '3')
                    target_num_btn = page.locator(f"//li[contains(@class, 'number') and text()='{current_page}'] | //button[text()='{current_page}'] | //a[text()='{current_page}']").first
                    if await target_num_btn.is_visible():
                        await target_num_btn.click()
                        clicked = True
                    else:
                        # 2. 尝试通用翻页按钮
                        next_btn = page.locator(".btn-next, .next, text='下一页', text='>'").first
                        if await next_btn.is_visible():
                            await next_btn.click()
                            clicked = True

                    if not clicked:
                        print(f"⚠️ 未能在页面底部识别或点击到第 {current_page} 页翻页按钮，准备切换策略...")
                        ui_pagination_success = False
                        break

                    await page.wait_for_timeout(2000)

                # 滚屏触发生鲜图片并抓取 DOM
                await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                await page.wait_for_timeout(1000)

                html_content = await page.content()
                soup = BeautifulSoup(html_content, 'html.parser')
                for el in soup(["script", "style", "svg", "meta", "link", "header", "footer", "nav", "noscript"]):
                    el.decompose()
                
                cleaned_text = soup.get_text(separator=' ', strip=True)
                self.parse_text_and_save(current_page, cleaned_text)
                
                current_page += 1

            await browser.close()

        # -------------------------------------------------------------
        # 🚨 策略 B：API 兜底处理 (若 UI 点击失效)
        # -------------------------------------------------------------
        if not ui_pagination_success:
            print(f"\n⚡ 启动策略 B：使用嗅探到的原生 API 进行跨页数据提取...")
            api_url = self.intercepted_api["url"]
            headers = self.intercepted_api["headers"]

            if api_url and "page=" in api_url:
                print(f"🔗 目标 API 模板: {api_url}")
                for p_num in range(current_page, max_pages + 1):
                    next_api_url = re.sub(r'page=\d+', f'page={p_num}', api_url)
                    try:
                        res = requests.get(next_api_url, headers=headers, timeout=10)
                        if res.status_code == 200:
                            data = res.json()
                            items = data.get("data", {}).get("list", []) if isinstance(data.get("data"), dict) else data.get("data", [])
                            if not items:
                                print(f"🛑 API 返回数据为空，抓取结束。")
                                break
                            
                            count = 0
                            for item in items:
                                name = item.get("goods_name") or item.get("title") or item.get("name")
                                price = item.get("price") or item.get("shop_price")
                                if name:
                                    self._append_to_csv(p_num, name, price)
                                    count += 1
                            print(f"🚀 [API 抓取成功] 第 {p_num} 页从原生 API 写入 {count} 条数据到 CSV。")
                        else:
                            print(f"❌ API 请求失败，状态码: {res.status_code}")
                            break
                    except Exception as e:
                        print(f"❌ API 请求发生异常: {e}")
                        break
            else:
                print("⚠️ 未捕捉到带 page= 参数的标准商品 API。")

        print(f"\n🎉 抓取任务完成！请打开目录下的 CSV 文件查看结果: {self.csv_filename}")

if __name__ == "__main__":
    agent = HybridWebAgent(csv_filename="times_grocery_hybrid.csv")
    url = "https://www.timesgrocery.cn/classifyprod/474?prod=1&title=%E7%94%9F%E9%B2%9C"
    # 调用的时刻不需要传 max_pages，全自动感知！如果你想手动指定最大页数，可以传入 max_pages=10
    asyncio.run(agent.run_hybrid_scrape(url))