using BookKeeper.Api.Features.Auth;
using BookKeeper.Api.Middleware;
using Microsoft.AspNetCore.Http;
using Xunit;

namespace BookKeeper.Api.Tests;

public class WebSessionSelectionTests
{
    [Theory]
    [InlineData("/api/users/me", "https", false, true)]
    [InlineData("/health/live", "https", false, false)]
    [InlineData("/api/users/me", "http", false, false)]
    [InlineData("/api/users/me", "https", true, false)]
    public void OnlySecureApiRequestsWithoutBearerHeadersSelectBrowserCookie(
        string path, string scheme, bool hasBearerHeader, bool usesCookie)
    {
        var context = new DefaultHttpContext();
        context.Request.Path = path;
        context.Request.Scheme = scheme;
        context.Request.Headers.Cookie = $"{WebSession.CookieName}=synthetic-session";
        if (hasBearerHeader)
        {
            context.Request.Headers.Authorization = "Bearer synthetic-token";
        }

        Assert.Equal(usesCookie, WebSessionProtection.UsesBrowserCookie(context));
    }
}
