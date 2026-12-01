# Stage 1: 编译前端静态产物
FROM node:20-bookworm-slim AS builder

ARG NPM_REGISTRY=https://registry.npmmirror.com
WORKDIR /app

# 仅拷贝 package.json，避免 macOS 生成的 package-lock.json 锁定 darwin 原生可选包导致 Linux 构建报错
COPY package.json ./
RUN npm install --registry=${NPM_REGISTRY}

COPY . .
RUN npm run build

# Stage 2: Nginx 托管静态资源并反向代理后端
FROM nginx:1.26-alpine

COPY --from=builder /app/dist /usr/share/nginx/html
COPY nginx.docker.conf /etc/nginx/conf.d/default.conf

EXPOSE 9096

CMD ["nginx", "-g", "daemon off;"]
