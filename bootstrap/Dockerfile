# 构建上下文是仓库根目录：docker build -f bootstrap/Dockerfile .
FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /src
COPY pom.xml lombok.config ./
COPY resources/format resources/format
COPY framework framework
COPY system system
COPY rag rag
COPY agent agent
COPY bootstrap bootstrap
RUN --mount=type=cache,target=/root/.m2 mvn -B -q -T 4 -pl bootstrap -am package -DskipTests \
  && mv bootstrap/target/bootstrap-*.jar /app.jar

FROM eclipse-temurin:17-jre
COPY --from=build /app.jar /app.jar
ENV TZ=Asia/Shanghai
RUN useradd --system app
USER app
EXPOSE 9090
HEALTHCHECK --interval=10s --timeout=5s --start-period=120s CMD bash -c '</dev/tcp/127.0.0.1/9090'
CMD ["java", "-jar", "/app.jar"]
