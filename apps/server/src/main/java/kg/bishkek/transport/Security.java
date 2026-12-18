package kg.bishkek.transport;

import jakarta.servlet.DispatcherType;
import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpMethod;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.AnonymousAuthenticationFilter;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;

@Configuration
class Security {
    static final String ROOT = "/api/v1";
    static final String RECEIPT = ROOT + "/runs/*/driver-commands/*/receipt/*";

    @Bean
    SecurityFilterChain workspaceSecurity(HttpSecurity http, Workspace workspace) throws Exception {
        return http.csrf(AbstractHttpConfigurer::disable)
                .requestCache(AbstractHttpConfigurer::disable)
                .sessionManagement(settings -> settings.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .addFilterBefore(new SessionFilter(workspace), AnonymousAuthenticationFilter.class)
                .exceptionHandling(errors -> errors
                        .authenticationEntryPoint((request, response, error) ->
                                write(response, new ApiException(401, "Войдите в рабочее пространство")))
                        .accessDeniedHandler((request, response, error) ->
                                write(response, new ApiException(403, request.getRequestURI().startsWith(ROOT + "/driver/")
                                        || request.getRequestURI().contains("/receipt/") ? "Доступно только водителю"
                                        : "Доступно только диспетчеру"))))
                .authorizeHttpRequests(auth -> auth
                        .dispatcherTypeMatchers(DispatcherType.ASYNC, DispatcherType.ERROR).permitAll()
                        .requestMatchers(HttpMethod.GET, ROOT + "/health", ROOT + "/network", ROOT + "/scenarios").permitAll()
                        .requestMatchers(HttpMethod.POST, ROOT + "/session").permitAll()
                        .requestMatchers(HttpMethod.DELETE, ROOT + "/session").permitAll()
                        .requestMatchers(HttpMethod.GET, ROOT + "/session").authenticated()
                        .requestMatchers(HttpMethod.GET, ROOT + "/driver/snapshot").hasAuthority("driver")
                        .requestMatchers(HttpMethod.PUT, RECEIPT).hasAuthority("driver")
                        .requestMatchers(ROOT + "/runs", ROOT + "/runs/**", ROOT + "/driver-assignments/**",
                                ROOT + "/experiment-groups", ROOT + "/experiment-groups/**", ROOT + "/comparisons")
                        .hasAuthority("dispatcher")
                        .anyRequest().permitAll())
                .build();
    }

    private static void write(HttpServletResponse response, ApiException error) throws IOException {
        response.setStatus(error.status());
        response.setContentType("application/json");
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        response.getWriter().write(Json.encode(error.dto()));
    }

    private static final class SessionFilter extends OncePerRequestFilter {
        private final Workspace workspace;

        private SessionFilter(Workspace workspace) {
            this.workspace = workspace;
        }

        @Override
        protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
                throws ServletException, IOException {
            // The v1 client uses a same-site Strict cookie. Reject cross-site requests before opening a session.
            String method = request.getMethod();
            if (!method.equals("GET") && !method.equals("HEAD") && "cross-site".equals(request.getHeader("Sec-Fetch-Site"))) {
                write(response, new ApiException(403, "Запрос из другого источника запрещён"));
                return;
            }
            String username;
            try {
                username = workspace.username(Workspace.token(request));
            } catch (DataAccessException error) {
                write(response, new ApiException(503, "DATABASE_ERROR", "База данных недоступна", null));
                return;
            }
            if (username != null) {
                var authentication = UsernamePasswordAuthenticationToken.authenticated(username, null,
                        List.of(new SimpleGrantedAuthority(Workspace.role(username))));
                SecurityContextHolder.getContext().setAuthentication(authentication);
            }
            chain.doFilter(request, response);
        }

        @Override
        protected boolean shouldNotFilter(HttpServletRequest request) {
            return !request.getRequestURI().startsWith(ROOT + "/") || request.getRequestURI().equals(ROOT + "/health");
        }
    }
}
