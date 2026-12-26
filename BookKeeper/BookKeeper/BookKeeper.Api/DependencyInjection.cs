using System.Reflection;
using System.Text;
using BookKeeper.Api.Clock;
using BookKeeper.Api.Database;
using BookKeeper.Api.Endpoints;
using BookKeeper.Api.Features.Auth;
using BookKeeper.Api.Health;
using BookKeeper.Api.Middleware;
using BookKeeper.Api.Services;
using BookKeeper.Api.Settings;
using FluentValidation;
using Microsoft.AspNetCore.Authentication.Cookies;
using Microsoft.AspNetCore.Authentication.JwtBearer;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Migrations;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.IdentityModel.Tokens;
using Microsoft.OpenApi.Models;
using Npgsql;
using OpenTelemetry;
using OpenTelemetry.Metrics;
using OpenTelemetry.Resources;
using OpenTelemetry.Trace;
using Quartz;
using static BookKeeper.Api.Features.Statistics.CreateStatisticOfDate;
using static BookKeeper.Api.Features.Statistics.CreateStatisticOfMonth;
using static BookKeeper.Api.Features.Statistics.CreateStatisticOfWeek;
using static BookKeeper.Api.Features.Statistics.CreateStatisticOfYear;

namespace BookKeeper.Api;

public static class DependencyInjection
{
    public static WebApplicationBuilder AddApiService(this WebApplicationBuilder builder)
    {
        builder.Services.AddEndpointsApiExplorer();
        builder.Services.AddSwaggerGen(options =>
        {
            options.SwaggerDoc("v1", new OpenApiInfo
            {
                Title = "BookKeeper API",
                Version = "v1",
                Description = "An API for managing personal finances."
            });
            options.CustomSchemaIds(t => t.FullName?.Replace("+", "."));
        });

        builder.Services.AddResponseCaching();
        builder.Services.AddHealthChecks()
            .AddCheck<PostgreSqlReadinessCheck>("postgresql", tags: ["ready"], timeout: TimeSpan.FromSeconds(3));

        Assembly assembly = typeof(Program).Assembly;

        builder.Services.AddEndpoints(assembly);

        return builder;
    }

    public static WebApplicationBuilder AddErrorHandling(this WebApplicationBuilder builder)
    {
        builder.Services.AddProblemDetails();

        builder.Services.AddExceptionHandler<ValidationExceptionHandler>();
        builder.Services.AddExceptionHandler<GlobalExceptionHandler>();
        return builder;
    }

    public static WebApplicationBuilder AddDatabase(this WebApplicationBuilder builder)
    {
        builder.Services.AddDbContext<ApplicationDbContext>(options =>
            options
                .UseNpgsql(
                    builder.Configuration.GetConnectionString("Database"),
                    npgsqlOptions => npgsqlOptions
                        .MigrationsHistoryTable(HistoryRepository.DefaultTableName, Schemas.Application))
                .UseSnakeCaseNamingConvention());

        builder.Services.AddDbContext<ApplicationIdentityDbContext>(options =>
            options
                .UseNpgsql(
                    builder.Configuration.GetConnectionString("Database"),
                    npgsqlOptions => npgsqlOptions
                        .MigrationsHistoryTable(HistoryRepository.DefaultTableName, Schemas.Identity))
                .UseSnakeCaseNamingConvention());

        return builder;
    }

    public static WebApplicationBuilder AddObservability(this WebApplicationBuilder builder)
    {
        builder.Services.AddOpenTelemetry()
            .ConfigureResource(resource => resource.AddService(builder.Environment.ApplicationName))
            .WithTracing(tracing => tracing
                .AddHttpClientInstrumentation()
                .AddAspNetCoreInstrumentation()
                .AddNpgsql()
                .AddQuartzInstrumentation())
            .WithMetrics(metrics => metrics
                .AddHttpClientInstrumentation()
                .AddAspNetCoreInstrumentation()
                .AddRuntimeInstrumentation())
            .UseOtlpExporter();

        builder.Logging.AddOpenTelemetry(options =>
        {
            options.IncludeScopes = true;
            options.IncludeFormattedMessage = true;
        });

        return builder;
    }

    public static WebApplicationBuilder AddApplicationServices(this WebApplicationBuilder builder)
    {
        builder.Services.AddValidatorsFromAssemblyContaining<Program>();
        builder.Services.AddHttpContextAccessor();
        builder.Services.AddMetrics();

        builder.Services.TryAddSingleton(TimeProvider.System);
        builder.Services.TryAddSingleton<IDateTimeProvider, DateTimeProvider>();

        builder.Services.AddTransient<TokenProvider>();
        builder.Services.AddMemoryCache();

        builder.Services.AddScoped<UserContext>();
        builder.Services.AddScoped<AccountCredentials>();
        builder.Services.AddScoped<WebSession>();

        return builder;
    }

    public static WebApplicationBuilder AddMediaR(this WebApplicationBuilder builder)
    {
        Assembly assembly = typeof(Program).Assembly;
        builder.Services.AddMediatR(config => config.RegisterServicesFromAssembly(assembly));

        return builder;
    }

    public static WebApplicationBuilder AddAuthenticationService(this WebApplicationBuilder builder)
    {
        const string apiAuthentication = "BookKeeper.Api";
        builder.Services.AddIdentity<IdentityUser, IdentityRole>()
            .AddEntityFrameworkStores<ApplicationIdentityDbContext>();

        builder.Services.Configure<JwtAuthOptions>(builder.Configuration.GetSection("Jwt"));

        JwtAuthOptions? jwtAuthOptions = builder.Configuration.GetSection("Jwt").Get<JwtAuthOptions>();

        if (string.IsNullOrWhiteSpace(jwtAuthOptions?.Key) || Encoding.UTF8.GetByteCount(jwtAuthOptions.Key) < 32)
        {
            throw new InvalidOperationException("Configure a JWT signing key of at least 32 bytes via environment or user secrets.");
        }

        builder.Services
            .AddAuthentication(options =>
            {
                options.DefaultAuthenticateScheme = apiAuthentication;
                options.DefaultChallengeScheme = JwtBearerDefaults.AuthenticationScheme;
                options.DefaultForbidScheme = JwtBearerDefaults.AuthenticationScheme;
            })
            .AddPolicyScheme(apiAuthentication, null, options =>
            {
                options.ForwardDefaultSelector = context => WebSessionProtection.UsesBrowserCookie(context)
                    ? WebSession.Scheme
                    : JwtBearerDefaults.AuthenticationScheme;
            })
            .AddCookie(WebSession.Scheme, options =>
            {
                options.Cookie.Name = WebSession.CookieName;
                options.Cookie.Path = "/";
                options.Cookie.SecurePolicy = CookieSecurePolicy.Always;
                options.Cookie.HttpOnly = true;
                options.Cookie.SameSite = SameSiteMode.Strict;
                options.SlidingExpiration = false;
                options.EventsType = typeof(WebSession);
            })
            .AddJwtBearer(options =>
            {
                options.TokenValidationParameters = new TokenValidationParameters
                {
                    ValidIssuer = jwtAuthOptions!.Issuer,
                    ValidAudience = jwtAuthOptions!.Audience,
                    IssuerSigningKey = new SymmetricSecurityKey(Encoding.UTF8.GetBytes(jwtAuthOptions!.Key))
                };
            });

        builder.Services.AddOptions<CookieAuthenticationOptions>(WebSession.Scheme)
            .Configure<TimeProvider>((options, clock) => options.TimeProvider = clock);
        builder.Services.AddAntiforgery(options =>
        {
            options.HeaderName = WebSessionEndpoints.CsrfHeader;
            options.SuppressReadingTokenFromFormBody = true;
            options.Cookie.Name = "__Host-BookKeeperCSRF";
            options.Cookie.Path = "/";
            options.Cookie.SecurePolicy = CookieSecurePolicy.Always;
            options.Cookie.HttpOnly = true;
            options.Cookie.SameSite = SameSiteMode.Strict;
        });
        builder.Services.AddAuthorization();

        return builder;
    }

    public static WebApplicationBuilder AddQuartz(this WebApplicationBuilder builder)
    {
        builder.Services.AddQuartz(configurator =>
        {
            var schedulerId = Guid.NewGuid();
            configurator.SchedulerId = $"default-id-{schedulerId}";
            configurator.SchedulerName = $"default-name-{schedulerId}";
        });

        builder.Services.AddQuartzHostedService(options =>
        {
            options.WaitForJobsToComplete = true;
        });

        builder.Services.ConfigureOptions<ConfigureCreateStatisticOfDateJob>();
        builder.Services.ConfigureOptions<ConfigureCreateStatisticOfMonthJob>();
        builder.Services.ConfigureOptions<ConfigureCreateStatisticOfWeekJob>();
        builder.Services.ConfigureOptions<ConfigureCreateStatisticOfYearJob>();

        return builder;
    }
}
