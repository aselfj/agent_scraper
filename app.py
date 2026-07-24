import os
import time
import threading
import asyncio
import pandas as pd
from datetime import datetime, time as dtime
import streamlit as st
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.jobstores.base import JobLookupError

# 导入 Harness 核心模块
from harness_engine import ScraperHarnessEngine, HarnessContext, run_harness_job

# =========================================================
# 0. 页面基础全局配置 (必须作为首行命令)
# =========================================================
st.set_page_config(
    page_title="Harness 智能采集引擎", 
    page_icon="🕷️", 
    layout="wide"
)

# 🎯 定义 Python 原生全局变量，跨后台线程与 Streamlit 线程安全共享状态
GLOBAL_JOB_CONTEXTS = {}
RUNNING_JOB_IDS = set()  # 🎯 记录当前真正处于运行状态的任务 ID

# =========================================================
# 1. 后台定时调度器初始化 (单例)
# =========================================================
@st.cache_resource
def get_scheduler():
    scheduler = BackgroundScheduler(daemon=True)
    scheduler.start()
    return scheduler

scheduler = get_scheduler()

# =========================================================
# 2. 后台任务执行与状态回传函数
# =========================================================
def run_harness_job_with_state(job_id: str, target_url: str, language: str, output_csv: str):
    """
    带状态回传的定时任务执行入口（安全跨线程版本）
    """
    print(f"⏰ [定时任务触发] Job: {job_id} | 目标: {target_url} | 语言: {language}")

    # 1. 标记运行状态
    RUNNING_JOB_IDS.add(job_id)
    
    # 2. 启动前先删除旧文件，防止状态误判
    if os.path.exists(output_csv):
        try:
            os.remove(output_csv)
        except Exception:
            pass    
    
    ctx = HarnessContext(
        target_url=target_url,
        language=language,
        csv_filename=output_csv
    )

    # 写入原生全局字典供 UI 轮询
    GLOBAL_JOB_CONTEXTS[job_id] = ctx
    
    engine = ScraperHarnessEngine(ctx)
    
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(engine.execute())
        loop.close()
        print(f"✅ [定时任务完成] {job_id} 数据已存入 {output_csv}")
    except Exception as e:
        print(f"❌ [定时任务失败] {job_id} 报错: {e}")
    finally:
        # 3. 运行结束移除标记
        if job_id in RUNNING_JOB_IDS:
            RUNNING_JOB_IDS.remove(job_id)

# =========================================================
# 3. 侧边栏配置区 (Sidebar)
# =========================================================
st.title("🕷️ Harness 自研 Agent 调度与定时自动化平台")

with st.sidebar:
    st.header("⚙️ 引擎配置")
    
    run_mode = st.radio(
        "选择运行模式",
        options=["🚀 立即单次运行", "⏰ 配置后台定时任务"],
        index=0
    )
    
    st.markdown("---")
    
    target_url = st.text_input(
        "目标网页 URL", 
        value="https://www.timesgrocery.cn/classifyprod/408?prod=1&title=Produce",
        help="请输入需要爬取的商品分类或列表页网址"
    )
    
    output_filename = st.text_input(
        "导出文件名", 
        value="scraped_result.csv"
    )
    
    lang_choice = st.selectbox(
        "锁定采集语言",
        options=["zh-CN", "en-US"],
        index=0,
        format_func=lambda x: "中文 (zh-CN)" if x == "zh-CN" else "English (en-US)",
        help="选定后，引擎将通过请求头与 LocalStorage 强制要求网页渲染对应语言"
    )

    st.markdown("---")

    if run_mode == "🚀 立即单次运行":
        start_btn = st.button("🚀 启动 Harness 引擎", type="primary", use_container_width=True)
    else:
        st.subheader("⏱️ 定时规则设置 (Cron)")
        col_h, col_m = st.columns([1, 1])

        with col_h:
            hour_options = [f"{h:02d}" for h in range(24)]
            selected_hour_str = st.selectbox(
                "时 (Hour)",
                options=hour_options,
                index=2,
                help="选择触发的小时"
            )

        with col_m:
            minute_options = [f"{m:02d}" for m in range(60)]
            selected_minute_str = st.selectbox(
                "分 (Minute)",
                options=minute_options,
                index=0,
                help="选择触发的分钟"
            )

        cron_hour = int(selected_hour_str)
        cron_minute = int(selected_minute_str)

        st.caption(f"📅 将在每天 **{selected_hour_str}:{selected_minute_str}** 自动触发")
        add_cron_btn = st.button("➕ 添加每日定时任务", type="primary", use_container_width=True)

# =========================================================
# 4. 主界面选项卡分区 (Main UI)
# =========================================================
tab_instant, tab_scheduler = st.tabs(["📡 即时运行面板", "🗓️ 后台定时任务管理"])

# ---------------------------------------------------------
# TAB 1: 即时运行面板
# ---------------------------------------------------------
with tab_instant:
    col1, col2 = st.columns([1, 1])

    with col1:
        st.subheader("📡 引擎实时状态日志")
        log_container = st.empty()

    with col2:
        st.subheader("📊 采集结果实时预览")
        table_container = st.empty()

    if run_mode == "🚀 立即单次运行" and 'start_btn' in locals() and start_btn:
        if not target_url:
            st.error("❌ 请输入有效的目标 URL！")
        else:
            if os.path.exists(output_filename):
                try:
                    os.remove(output_filename)
                except Exception:
                    pass

            ctx = HarnessContext(
                target_url=target_url, 
                language=lang_choice,
                csv_filename=output_filename
            )
            engine = ScraperHarnessEngine(ctx)

            status_text = st.status("Harness 初始化中...", expanded=True)

            def thread_target():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(engine.execute())
                loop.close()

            worker_thread = threading.Thread(target=thread_target, daemon=True)
            worker_thread.start()

            # 主线程安全轮询 UI
            while worker_thread.is_alive():
                status_text.update(
                    label=f"当前状态: **{ctx.state.name}** | 语言: **{ctx.language}** | 进度: {ctx.current_page}/{ctx.max_pages} 页",
                    state="running"
                )
                
                log_container.info(
                    f"⚙️ **引擎正在运行**\n\n"
                    f"- **状态**: `{ctx.state.name}`\n"
                    f"- **当前页数**: {ctx.current_page} / {ctx.max_pages}\n"
                    f"- **已抓取条数**: {len(ctx.captured_data) if hasattr(ctx, 'captured_data') else 0} 条"
                )
                
                if os.path.exists(output_filename):
                    try:
                        df = pd.read_csv(output_filename)
                        if not df.empty:
                            table_container.dataframe(df.tail(10), width="stretch")
                    except Exception:
                        pass
                
                time.sleep(1)

            worker_thread.join()

            status_text.update(label="🎉 调度任务成功完成！", state="complete")
            log_container.success("✅ 所有页面抓取与数据清洗已全部结束。")
            
            if os.path.exists(output_filename):
                df_final = pd.read_csv(output_filename)
                st.success(f"共成功抓取并清洗 {len(df_final)} 条商品数据！")
                
                st.download_button(
                    label="📥 下载完整 CSV 数据",
                    data=df_final.to_csv(index=False, encoding='utf-8-sig'),
                    file_name=output_filename,
                    mime="text/csv"
                )

# ---------------------------------------------------------
# TAB 2: 后台定时任务管理面板
# ---------------------------------------------------------
with tab_scheduler:
    st.subheader("⏰ 已激活的后台定时任务")
    
    # 1. 响应创建定时任务按钮
    if run_mode == "⏰ 配置后台定时任务" and 'add_cron_btn' in locals() and add_cron_btn:
        if not target_url:
            st.error("❌ 请输入有效的目标 URL！")
        else:
            job_id = f"job_{int(time.time())}"
            task_output_csv = f"task_{job_id}_{output_filename}"
            
            scheduler.add_job(
                func=run_harness_job_with_state,
                trigger='cron',
                hour=cron_hour,
                minute=cron_minute,
                args=[job_id, target_url, lang_choice, task_output_csv],
                id=job_id,
                replace_existing=True
            )
            
            st.session_state["just_added_job_id"] = job_id
            st.rerun()

    # 2. 高亮新增提示
    if st.session_state.get("just_added_job_id"):
        new_id = st.session_state["just_added_job_id"]
        st.success(f"🎉 **成功添加定时任务！** 任务 ID: `{new_id}`，已自动在后台激活运行。")
        st.session_state["just_added_job_id"] = None

    # 3. 渲染定时任务表格与操作行
    jobs = scheduler.get_jobs()
    if not jobs:
        st.info("💡 当前后台暂无运行中的定时任务。可在侧边栏切换模式进行添加。")
    else:
        # 表头
        header_cols = st.columns([1.5, 2, 1, 2.5, 1.2, 1.5, 2])
        header_cols[0].markdown("**任务 ID**")
        header_cols[1].markdown("**下次触发时间**")
        header_cols[2].markdown("**规则**")
        header_cols[3].markdown("**目标 URL**")
        header_cols[4].markdown("**语言**")
        header_cols[5].markdown("**最新状态**")
        header_cols[6].markdown("**操作区**")
        st.markdown("---")

        for j in jobs:
            job_id = j.id
            target_url_arg = j.args[1] if len(j.args) > 1 else "N/A"
            lang_arg = j.args[2] if len(j.args) > 2 else "N/A"
            csv_path = j.args[3] if len(j.args) > 3 else "N/A"
            next_run = str(j.next_run_time)

            row_cols = st.columns([1.5, 2, 1, 2.5, 1.2, 1.5, 2])

            # 基础信息渲染
            row_cols[0].code(job_id)
            row_cols[1].caption(next_run)
            row_cols[2].write(f"{j.trigger.fields[4]}:{j.trigger.fields[5]}")
            row_cols[3].text(target_url_arg[:25] + "..." if len(target_url_arg) > 25 else target_url_arg)
            row_cols[4].write(lang_arg)

            # 状态精准判定与渲染
            job_ctx = GLOBAL_JOB_CONTEXTS.get(job_id)
            is_running = job_id in RUNNING_JOB_IDS

            if is_running:
                if job_ctx:
                    state_name = getattr(job_ctx.state, "name", str(job_ctx.state))
                    curr_p = getattr(job_ctx, "current_page", 1)
                    max_p = getattr(job_ctx, "max_pages", 1)
                    row_cols[5].warning(f"⚡ {state_name} ({curr_p}/{max_p}页)")
                else:
                    row_cols[5].warning("⚡ 引擎启动中...")
            else:
                if job_ctx and getattr(job_ctx.state, "name", "") == "ERROR":
                    row_cols[5].error("❌ 运行失败")
                elif os.path.exists(csv_path):
                    row_cols[5].success("🎉 已完成")
                else:
                    row_cols[5].info("😴 等待触发")

            # 操作区（行内删除 + 激活下载）
            with row_cols[6]:
                btn_col1, btn_col2 = st.columns([1, 1])
                
                with btn_col1:
                    if st.button("🗑️", key=f"del_{job_id}", help="删除此定时任务"):
                        try:
                            scheduler.remove_job(job_id)
                            if job_id in GLOBAL_JOB_CONTEXTS:
                                del GLOBAL_JOB_CONTEXTS[job_id]
                            st.toast(f"已成功删除任务: {job_id}", icon="🗑️")
                            time.sleep(0.5)
                            st.rerun()
                        except Exception:
                            st.error("删除失败")

                with btn_col2:
                    if os.path.exists(csv_path):
                        try:
                            df_task = pd.read_csv(csv_path)
                            st.download_button(
                                label="📥",
                                data=df_task.to_csv(index=False, encoding='utf-8-sig'),
                                file_name=f"result_{job_id}.csv",
                                mime="text/csv",
                                key=f"dl_{job_id}",
                                help="下载抓取到的商品数据 CSV"
                            )
                        except Exception:
                            st.button("📥", key=f"dl_err_{job_id}", disabled=True)
                    else:
                        st.button("📥", key=f"dl_dis_{job_id}", disabled=True, help="任务尚未触发，无文件可下载")

            st.markdown("<hr style='margin: 5px 0;'>", unsafe_allow_html=True)

    # 4. 后台任务执行时的 UI 自动轮询刷新（每 2 秒）
    if len(RUNNING_JOB_IDS) > 0:
        time.sleep(2)
        st.rerun()