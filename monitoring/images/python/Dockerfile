# Same upstream Python/Alpine release; inherited libraries updated, no extra tools.
FROM python:3.12.16-alpine3.25
RUN apk add --no-cache --upgrade \
    'busybox>=1.38.0-r12' 'busybox-binsh>=1.38.0-r12' 'ssl_client>=1.38.0-r12' \
    'sqlite-libs>=3.54.1-r1'
