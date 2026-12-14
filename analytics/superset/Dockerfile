FROM apache/superset:5.0.0
USER root
RUN uv pip install --python /app/.venv/bin/python 'trino[sqlalchemy]==0.336.0' 'psycopg2-binary==2.9.10'
COPY --chown=superset:superset superset_config.py bootstrap.py /app/pythonpath/
USER superset
ENV SUPERSET_CONFIG_PATH=/app/pythonpath/superset_config.py
