using BookKeeper.Api.Features.Auth;
using Microsoft.AspNetCore.Antiforgery;

namespace BookKeeper.Api.Middleware;

internal sealed class WebSessionProtection(RequestDelegate next)
{
    public static bool UsesBrowserCookie(HttpContext context) =>
        context.Request.Path.StartsWithSegments("/api") && context.Request.IsHttps
        && !context.Request.Headers.ContainsKey("Authorization")
        && context.Request.Cookies.ContainsKey(WebSession.CookieName);

    public async Task InvokeAsync(HttpContext context, IAntiforgery antiforgery)
    {
        bool sessionEndpoint = context.Request.Path.StartsWithSegments(WebSessionEndpoints.Path);
        if (sessionEndpoint && !context.Request.IsHttps)
        {
            await Results.Problem(statusCode: StatusCodes.Status400BadRequest, title: "WebSession.HttpsRequired")
                .ExecuteAsync(context);
            return;
        }

        if (sessionEndpoint && context.Request.Headers.ContainsKey("Authorization"))
        {
            await Results.Problem(statusCode: StatusCodes.Status400BadRequest, title: "WebSession.CookieOnly")
                .ExecuteAsync(context);
            return;
        }

        bool cookie = UsesBrowserCookie(context);
        if (sessionEndpoint || cookie)
        {
            context.Response.Headers.CacheControl = "no-store";
        }

        string method = context.Request.Method;
        bool changesState = !HttpMethods.IsGet(method) && !HttpMethods.IsHead(method) && !HttpMethods.IsOptions(method);
        bool requiresCsrf = context.GetEndpoint()?.Metadata.GetMetadata<WebSessionEndpoints.RequiresCsrf>() is not null;
        if (requiresCsrf || changesState && cookie && context.User.Identity?.IsAuthenticated == true)
        {
            try
            {
                await antiforgery.ValidateRequestAsync(context);
            }
            catch (AntiforgeryValidationException)
            {
                await Results.Problem(statusCode: StatusCodes.Status400BadRequest, title: "WebSession.InvalidCsrf")
                    .ExecuteAsync(context);
                return;
            }
        }

        await next(context);
    }
}
