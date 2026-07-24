import streamlit as st
import os
import pandas as pd
import threading
import time
import asyncio
from datetime import datetime, time as dtime
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.jobstores.base import JobLookupError

# 导入 Harness 核心模块
from harness_engine import ScraperHarnessEngine, HarnessContext, run_harness_job

# ---------------------------------------------------------
# 0. 页面基础全局配置 (必须作为首行命令)
# ---------------------------------------------------------
st.set_page_config(
    page_title="Harness 智能采集引擎", 
    page_icon="🕷️", 
    layout="wide"
)

# ---------------------------------------------------------
# 1. 全局初始化后台定时调度器（使用 @st.cache_resource 保持单例）
# ---------------------------------------------------------
@st.cache_resource
def get_scheduler():
    scheduler = BackgroundScheduler(daemon=True)
    scheduler.start()
    return scheduler

scheduler = get_scheduler()

st.title("🕷️ Harness 自研 Agent 调度与定时自动化平台")

# ---------------------------------------------------------
# 2. 侧边栏配置区 (Sidebar)
# ---------------------------------------------------------
with st.sidebar:
    st.header("⚙️ 引擎配置")
    
    # 模式选择
    run_mode = st.radio(
        "选择运行模式",
        options=["🚀 立即单次运行", "⏰ 配置后台定时任务"],
        index=0
    )
    
    st.markdown("---")
    
    # 基础参数配置
    target_url = st.text_input(
        "目标网页 URL", 
        value="https://www.timesgrocery.cn/classifyprod/408?prod=1&title=Produce",
        help="请输入需要爬取的商品分类或列表页网址"
    )
    
    output_filename = st.text_input(
        "导出文件名", 
        value="scraped_result.csv"
    )
    
    # 语言选择（直接传给 Context 的语言代码）
    lang_choice = st.selectbox(
        "锁定采集语言",
        options=["zh-CN", "en-US"],
        index=0,
        format_func=lambda x: "中文 (zh-CN)" if x == "zh-CN" else "English (en-US)",
        help="选定后，引擎将通过请求头与 LocalStorage 强制要求网页渲染对应语言"
    )

    st.markdown("---")

    # 根据不同模式显示操作按钮与专属配置
    if run_mode == "🚀 立即单次运行":
        start_btn = st.button("🚀 启动 Harness 引擎", type="primary", use_container_width=True)
    else:
        st.subheader("⏱️ 定时规则设置 (Cron)")
        # 🎯 将侧边栏划分为左右两列：左边选小时，右边选分钟
        col_h, col_m = st.columns([1, 1])

        with col_h:
            # 格式化生成 00 ~ 23 的小时列表
            hour_options = [f"{h:02d}" for h in range(24)]
            selected_hour_str = st.selectbox(
                "时 (Hour)",
                options=hour_options,
                index=2,  # 默认选中 "02"
                help="选择触发的小时"
            )

        with col_m:
            # 格式化生成 00 ~ 59 的分钟列表
            minute_options = [f"{m:02d}" for m in range(60)]
            selected_minute_str = st.selectbox(
                "分 (Minute)",
                options=minute_options,
                index=0,  # 默认选中 "00"
                help="选择触发的分钟"
            )

        # 转回整数供 APScheduler 使用
        cron_hour = int(selected_hour_str)
        cron_minute = int(selected_minute_str)

        # 实时显示预览提示
        st.caption(f"📅 将在每天 **{selected_hour_str}:{selected_minute_str}** 自动触发")

        add_cron_btn = st.button("➕ 添加每日定时任务", type="primary", use_container_width=True)

# ---------------------------------------------------------
# 3. 主界面选项卡分区 (Main UI)
# ---------------------------------------------------------
tab_instant, tab_scheduler = st.tabs(["📡 即时运行面板", "🗓️ 后台定时任务管理"])

# =========================================================
# TAB 1: 即时运行面板
# =========================================================
with tab_instant:
    col1, col2 = st.columns([1, 1])

    with col1:
        st.subheader("📡 引擎实时状态日志")
        log_container = st.empty()

    with col2:
        st.subheader("📊 采集结果实时预览")
        table_container = st.empty()

    # 处理单次立即运行逻辑
    if run_mode == "🚀 立即单次运行" and 'start_btn' in locals() and start_btn:
        if not target_url:
            st.error("❌ 请输入有效的目标 URL！")
        else:
            # 1. 存在旧文件时重置 CSV
            if os.path.exists(output_filename):
                try:
                    os.remove(output_filename)
                except Exception:
                    pass

            # 2. 初始化 Context 与 Engine
            ctx = HarnessContext(
                target_url=target_url, 
                language=lang_choice,
                csv_filename=output_filename
            )
            engine = ScraperHarnessEngine(ctx)

            status_text = st.status("Harness 初始化中...", expanded=True)

            # 3. 在独立子线程中运行 asyncio loop，防止 Streamlit UI 死锁卡死
            def thread_target():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(engine.execute())
                loop.close()

            worker_thread = threading.Thread(target=thread_target, daemon=True)
            worker_thread.start()

            # 4. 主线程进行安全轮询，更新状态与 CSV 数据预览
            while worker_thread.is_alive():
                # 状态与进度更新
                status_text.update(
                    label=f"当前状态: **{ctx.state.name}** | 语言: **{ctx.language}** | 进度: {ctx.current_page}/{ctx.max_pages} 页",
                    state="running"
                )
                
                # 在 log_container 中输出友好日志
                log_container.info(
                    f"⚙️ **引擎正在运行**\n\n"
                    f"- **状态**: `{ctx.state.name}`\n"
                    f"- **当前页数**: {ctx.current_page} / {ctx.max_pages}\n"
                    f"- **已抓取条数**: {len(ctx.captured_data) if hasattr(ctx, 'captured_data') else 0} 条"
                )
                
                # 实时刷新 CSV 数据表格
                if os.path.exists(output_filename):
                    try:
                        df = pd.read_csv(output_filename)
                        if not df.empty:
                            # 采用 Streamlit 新版 width="stretch" 规避警告
                            table_container.dataframe(df.tail(10), width="stretch")
                    except Exception:
                        pass
                
                time.sleep(1) # 轮询间隔

            # 等待线程安全结束
            worker_thread.join()

            # 5. 完成后的 UI 收尾展示
            status_text.update(label="🎉 调度任务成功完成！", state="complete")
            log_container.success("✅ 所有页面抓取与数据清洗已全部结束。")
            
            # 导出一键下载按钮
            if os.path.exists(output_filename):
                df_final = pd.read_csv(output_filename)
                st.success(f"共成功抓取并清洗 {len(df_final)} 条商品数据！")
                
                st.download_button(
                    label="📥 下载完整 CSV 数据",
                    data=df_final.to_csv(index=False, encoding='utf-8-sig'),
                    file_name=output_filename,
                    mime="text/csv"
                )

# =========================================================
# TAB 2: 后台定时任务管理面板
# =========================================================
with tab_scheduler:
    st.subheader("⏰ 已激活的后台定时任务")
    
    # 1. 响应创建定时任务按钮
    if run_mode == "⏰ 配置后台定时任务" and 'add_cron_btn' in locals() and add_cron_btn:
        if not target_url:
            st.error("❌ 请输入有效的目标 URL！")
        else:
            job_id = f"job_{int(time.time())}"
            
            # 注册定时任务到后台 APScheduler
            scheduler.add_job(
                func=run_harness_job,
                trigger='cron',
                hour=cron_hour,
                minute=cron_minute,
                args=[target_url, lang_choice, output_filename],
                id=job_id,
                replace_existing=True
            )
            st.success(f"🎉 定时任务配置成功！已创建任务 ID: `{job_id}`，将在每天 `{cron_hour:02d}:{cron_minute:02d}` 自动唤醒引擎执行。")

    # 2. 读取并渲染所有活跃任务列表
    jobs = scheduler.get_jobs()
    if not jobs:
        st.info("💡 当前后台暂无运行中的定时任务。可在侧边栏切换模式进行添加。")
    else:
        job_list = []
        for j in jobs:
            job_list.append({
                "任务 ID (ID)": j.id,
                "下次触发时间 (Next Run)": str(j.next_run_time),
                "Cron 规则": str(j.trigger),
                "目标 URL": j.args[0] if len(j.args) > 0 else "N/A",
                "采集语言": j.args[1] if len(j.args) > 1 else "N/A",
                "输出文件名": j.args[2] if len(j.args) > 2 else "N/A"
            })
        
        # 展显任务表格
        st.dataframe(pd.DataFrame(job_list), width="stretch")
        
        # 3. 提供任务手动删除/管理功能
        st.markdown("---")
        st.subheader("🗑️ 管理或删除任务")
        del_col1, del_col2 = st.columns([3, 1])
        
        with del_col1:
            selected_job_id = st.selectbox(
                "选择需要取消的定时任务 ID", 
                options=[j.id for j in jobs]
            )
            
        with del_col2:
            st.write(" ") # 用于对齐高度的间距
            st.write(" ")
            if st.button("❌ 立即取消所选任务", type="secondary", use_container_width=True):
                try:
                    scheduler.remove_job(selected_job_id)
                    st.warning(f"已成功取消后台任务: `{selected_job_id}`")
                    st.rerun()
                except JobLookupError:
                    st.error("未能找到对应任务，可能已被删除。")