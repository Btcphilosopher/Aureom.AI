# Barclays Nexus web
# Next.js resolves rewrites() and inlines NEXT_PUBLIC_* at build time, so the API location is a build argument.
FROM node:22-alpine AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG NEXUS_API_URL=http://api:8000
ARG NEXT_PUBLIC_BRAND_NAME="Barclays Nexus"
ARG NEXT_PUBLIC_NEXUS_WS_URL=""
ENV NEXUS_API_URL=$NEXUS_API_URL \
    NEXT_PUBLIC_BRAND_NAME=$NEXT_PUBLIC_BRAND_NAME \
    NEXT_PUBLIC_NEXUS_WS_URL=$NEXT_PUBLIC_NEXUS_WS_URL
RUN npm run build

FROM node:22-alpine
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
COPY --from=build --chown=node:node /app ./
USER node
EXPOSE 3000
CMD ["npm", "start"]
