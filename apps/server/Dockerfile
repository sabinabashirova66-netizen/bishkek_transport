FROM maven:3.9.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY apps/server/pom.xml apps/server/pom.xml
COPY apps/server/src apps/server/src
COPY contracts/openapi.yaml contracts/openapi.yaml
RUN --mount=type=cache,target=/root/.m2/repository mvn -B -f apps/server/pom.xml -DskipTests package

FROM eclipse-temurin:21-jre-alpine
WORKDIR /app
COPY --from=build /src/apps/server/target/transport-server-1.0.0.jar /app/server.jar
USER 10001
EXPOSE 8000
ENTRYPOINT ["java", "-jar", "/app/server.jar"]
