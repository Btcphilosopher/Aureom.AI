# API gateway and web interface. Build from the bank-polski directory: docker build -f deploy/gateway/Dockerfile .
FROM node:22-alpine AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM nginxinc/nginx-unprivileged:stable-alpine
COPY deploy/gateway/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY deploy/gateway/routes /etc/nginx/routes
COPY --from=build /src/dist /usr/share/nginx/html
# ROUTES: monolith (everything goes to "api") or services (one address per service).
# SERVICE_SUFFIX: appended to the service name; Kubernetes needs the full name, e.g. ".bankpolski.svc.cluster.local".
# TRUSTED_PROXY: address range of the load balancer in front, whose X-Forwarded-For is believed.
ENV NGINX_ENTRYPOINT_LOCAL_RESOLVERS=1 ROUTES=monolith SERVICE_SUFFIX="" TRUSTED_PROXY=127.0.0.1
EXPOSE 8080
