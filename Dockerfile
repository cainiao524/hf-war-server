FROM python:3.12-slim
WORKDIR /app
COPY server.py admin.py ai_api.py campaigns.py customplanets.py orders.py validate.py config.json ./
COPY admin ./admin
COPY tools ./tools
COPY config.examples ./config.examples
COPY data ./data
RUN useradd --system --home /app --shell /usr/sbin/nologin hfwar \
    && chown -R hfwar:hfwar /app
USER hfwar
EXPOSE 5093
ENV HF_WAR_BIND=0.0.0.0 HF_WAR_PORT=5093
CMD ["python", "server.py"]
