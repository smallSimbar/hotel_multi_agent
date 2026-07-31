FROM python:3.13-slim AS runtime

# 关闭字节码文件并让容器日志实时输出。
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv/hotel-agent

# 使用非 root 用户运行 API，降低容器逃逸后的权限。
RUN groupadd --system hotel && useradd --system --gid hotel hotel

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 运行时只复制应用、迁移和静态资源，不包含测试与本地数据。
COPY app ./app
COPY migrations ./migrations
COPY static ./static

RUN mkdir -p /srv/hotel-agent/data && \
    chown -R hotel:hotel /srv/hotel-agent/data /srv/hotel-agent/app/rag/docs

USER hotel
EXPOSE 8000

CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
