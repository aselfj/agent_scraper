# 使用 Playwright 官方 Python 基础镜像（内置全套 Chromium 依赖）
FROM mcr.microsoft.com/playwright/python:v1.40.0-jammy

# 设置工作目录
WORKDIR /app

# 复制依赖文件并安装
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制代码到容器中
COPY . .

# 暴露 Streamlit 默认端口
EXPOSE 8501

# 设置环境变量（避免 Python 输出被缓冲）
ENV PYTHONUNBUFFERED=1

# 启动 Streamlit 应用
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0"]