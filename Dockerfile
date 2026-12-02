FROM python:3.13-alpine
RUN apk add --no-cache openssl && addgroup -S scaler && adduser -S -G scaler scaler
WORKDIR /app
COPY --chown=scaler:scaler scaler/ /app/scaler/
RUN chmod -R a+rX /app/scaler
USER scaler
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ENTRYPOINT ["python3", "-m", "scaler"]
CMD ["--once"]
