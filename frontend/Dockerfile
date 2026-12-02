# Stage 1: 编译前端静态产物
FROM node:20-bookworm-slim AS builder

ARG NPM_REGISTRY=https://registry.npmmirror.com
WORKDIR /app

# 拷贝 package.json 与 package-lock.json 锁定依赖版本，并补齐当前 Linux 架构对应的 Rollup 原生包
COPY package.json package-lock.json* ./
RUN npm install --registry=${NPM_REGISTRY} \
    && if [ "$(uname -m)" = "x86_64" ]; then npm install --no-save @rollup/rollup-linux-x64-gnu --registry=${NPM_REGISTRY}; fi \
    && if [ "$(uname -m)" = "aarch64" ]; then npm install --no-save @rollup/rollup-linux-arm64-gnu --registry=${NPM_REGISTRY}; fi

COPY . .
RUN npm run build

# Stage 2: Nginx 托管静态资源并反向代理后端
FROM nginx:1.26-alpine

COPY --from=builder /app/dist /usr/share/nginx/html
COPY nginx.docker.conf /etc/nginx/conf.d/default.conf

EXPOSE 9096

CMD ["nginx", "-g", "daemon off;"]
