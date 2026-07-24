import asyncio
import os
from dotenv import load_dotenv
from browser_use import Agent, ChatGoogle, Browser

load_dotenv()

# 读取并脱水清洗 API Key
raw_api_key = os.getenv("GOOGLE_API_KEY", "")
api_key = raw_api_key.strip("= \t\n\r\"'")

async def main():
    # 1. 实例化 LangChain 的 Google 大模型
    llm = ChatGoogle(
        model="gemini-3.1-flash-lite",
        api_key=api_key  # 替换为你在 Google AI Studio 申请的以 AIzaSy 开头的字符串
    )

    # 🎯 严格遵照文档：参数直接写在 Browser 内部，彻底不要 BrowserConfig 类
    browser = Browser(
        headless=True,           # 本地调试设为 False 查看弹窗动画，进 Docker 记得改成 True
        window_size={'width': 1000, 'height': 700}
    )
    
    # 🎯 核心：在 Task 中明确告诉 AI 抓取的字段以及保存的要求
    task = """
    你现在的核心任务是访问生鲜分类页面，切换为中文系统，并【逐页遍历所有分页器标签，将每一页的商品列表截取长图保存】。
    注意：在这个任务中，你不需要输出任何商品的 JSON 数据，你唯一的目标是确保每一页都成功保存了高清截图！

    【第一步：就地强制修改语言（已验证有效，直接执行）】
    1. 进入分类页面后，立即执行以下代码并就地刷新：
    `localStorage.setItem('language', 'zh-CN'); localStorage.setItem('languagesrc', 'https://admin.timesgrocery.cn/static/apiimage/cn.jpeg'); sessionStorage.setItem('language', 'zh-CN'); location.reload();`
    2. 刷新后，如果页面被重定向，允许你使用 `open_url` 重新拉取一次目标分类 URL：https://www.timesgrocery.cn/classifyprod/474?prod=1&title=%E7%94%9F%E9%B2%9C

    【第二步：逐页滚动、加载并截图（🎯核心审计铁律）】
    1. 观察页面底部，找到形如“1、2、3、...、17”的数字分页标签。你必须从第 1 页开始，逐页往后采集。
    2. 对于每一个当前页面，必须严格执行以下三步曲：
    a. **充分滚动**：持续向下滚动页面，直到该页面的所有商品卡片、价格以及底部的分页器都完全渲染出来。如果中途看到“加载更多”按钮，请点击它。
    b. ⚠️**强制调用截图工具**：确保当前页的所有中文商品清晰可见后，【必须显式调用 `take_screenshot` 工具】（或框架内置的截图/保存动作），将整页的商品列表保存下来。这是 Judge 审计的核心指标，每访问一页都必须留下一条截图工具的调用痕迹！
    c. **点击下一页**：截图成功后，在底部找到并点击**下一个数字分页标签**（例如从第 1 页点击进入第 2 页，依此类推），直到最后一页全部访问并截图完毕。

    【第三步：完成任务】
    1. 当你确认所有的分页标签（例如直到最后一页）都已经完成了“滚动 -> 截图留痕 -> 翻页”的完整闭环后，即可收工。
    2. 严禁凭空胡编任何商品数据。在最终输出中，你只需要简单回复一行文本报告战果即可，例如：“成功完成所有分页的滚动与长截图采集痕迹。”
    3. 确认所有截图动作执行完毕后，调用 `done` 结束任务。
    """
    
    # 3. 此时传入将不再报错
    agent = Agent(task=task, llm=llm, action_delay=2.0, browser=browser)
    
    # 运行智能体
    await agent.run()
    


if __name__ == "__main__":
    asyncio.run(main())