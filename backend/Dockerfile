# 后端容器：Python 3.13 + 本地评分库（钉 commit，避免部署漂移）
#
# 构建（backend 目录）：
#   docker build -t stock-discipline-api .
# 运行：
#   docker run --env-file .env -p 8000:8000 stock-discipline-api
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 评分库通过 git 安装；slim 镜像不带 git
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# 依赖先装：改代码不会打掉这一层
COPY requirements.txt .
RUN pip install -r requirements.txt \
    && pip install "trade-discipline[mcp] @ git+https://github.com/Mosuka-mi/trade-discipline.git@ed02fc0c378f7fd9014991d410cb0ee9aa379997"

COPY . .

EXPOSE 8000

# 托管平台用 PORT 注入；启动前跑迁移（幂等），失败则容器不启动
CMD ["sh", "-c", "alembic upgrade head && uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]