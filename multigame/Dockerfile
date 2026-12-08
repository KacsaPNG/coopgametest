FROM python:3.12-slim

WORKDIR /app

# The relay import path only needs shared/ + server/, not pygame.
COPY run.py ./
COPY shared ./shared
COPY server ./server

ENV PYTHONUNBUFFERED=1
ENV PORT=5555
EXPOSE 5555

CMD ["python", "run.py", "--relay"]
