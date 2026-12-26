using System.Globalization;
using System.Security.Claims;
using BookKeeper.Api.Database;
using BookKeeper.Api.Extensions;
using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Authentication.Cookies;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Storage;
using Microsoft.Extensions.Options;

namespace BookKeeper.Api.Features.Auth;

internal sealed class WebSession(
    ApplicationIdentityDbContext database,
    IUserClaimsPrincipalFactory<IdentityUser> claimsFactory,
    IOptions<IdentityOptions> identityOptions,
    TimeProvider clock) : CookieAuthenticationEvents
{
    public const string Scheme = "BookKeeper.WebSession";
    public const string CookieName = "__Host-BookKeeperSession";
    private const string SessionClaim = "bookkeeper:session_id";
    private static readonly TimeSpan Lifetime = TimeSpan.FromHours(8);

    public async Task<AuthenticationTicket> StartAsync(
        IdentityUser user, ClaimsPrincipal previousPrincipal, CancellationToken cancellationToken)
    {
        DateTimeOffset now = clock.GetUtcNow();
        DateTimeOffset expires = now.Add(Lifetime);
        ClaimsPrincipal principal = await claimsFactory.CreateAsync(user);
        var identity = (ClaimsIdentity)principal.Identity!;
        string sessionId = Guid.NewGuid().ToString("N");
        identity.AddClaim(new Claim(SessionClaim, sessionId));

        string nowValue = FormatExpiry(now);
        string? previousUserId = previousPrincipal.GetIdentityId();
        string? previousSessionId = previousPrincipal.FindFirstValue(SessionClaim);

        await using IDbContextTransaction transaction = await database.Database.BeginTransactionAsync(cancellationToken);

        if (previousUserId is not null && previousSessionId is not null)
        {
            await DeleteAsync(previousUserId, previousSessionId, cancellationToken);
        }

        await Sessions()
            .Where(session => session.UserId == user.Id && string.Compare(session.Value, nowValue) <= 0)
            .ExecuteDeleteAsync(cancellationToken);
        database.Add(new IdentityUserToken<string>
        {
            UserId = user.Id,
            LoginProvider = Scheme,
            Name = sessionId,
            Value = FormatExpiry(expires),
        });
        await database.SaveChangesAsync(cancellationToken);
        await transaction.CommitAsync(cancellationToken);

        return new AuthenticationTicket(principal, new AuthenticationProperties
        {
            IssuedUtc = now,
            ExpiresUtc = expires,
            IsPersistent = true,
            AllowRefresh = false,
        }, Scheme);
    }

    public override async Task ValidatePrincipal(CookieValidatePrincipalContext context)
    {
        string? userId = context.Principal?.GetIdentityId();
        string? sessionId = context.Principal?.FindFirstValue(SessionClaim);
        string? stamp = context.Principal?.FindFirstValue(identityOptions.Value.ClaimsIdentity.SecurityStampClaimType);
        DateTimeOffset now = clock.GetUtcNow();
        string nowValue = FormatExpiry(now);

        bool active = userId is not null && sessionId is not null && stamp is not null
            && context.Properties.ExpiresUtc is { } expires && expires > now
            && await (
                from session in Sessions()
                join user in database.Users on session.UserId equals user.Id
                where session.UserId == userId && session.Name == sessionId && user.SecurityStamp == stamp
                    && string.Compare(session.Value, nowValue) > 0
                select session.Name
            ).AnyAsync(context.HttpContext.RequestAborted);

        if (!active)
        {
            context.RejectPrincipal();
        }
    }

    public override Task RedirectToLogin(RedirectContext<CookieAuthenticationOptions> context)
    {
        context.Response.StatusCode = StatusCodes.Status401Unauthorized;
        return Task.CompletedTask;
    }

    public override Task RedirectToAccessDenied(RedirectContext<CookieAuthenticationOptions> context)
    {
        context.Response.StatusCode = StatusCodes.Status403Forbidden;
        return Task.CompletedTask;
    }

    public async Task RevokeAsync(ClaimsPrincipal principal, CancellationToken cancellationToken)
    {
        string? userId = principal.GetIdentityId();
        string? sessionId = principal.FindFirstValue(SessionClaim);
        if (userId is not null && sessionId is not null)
        {
            await DeleteAsync(userId, sessionId, cancellationToken);
        }
    }

    private IQueryable<IdentityUserToken<string>> Sessions() =>
        database.Set<IdentityUserToken<string>>().Where(session => session.LoginProvider == Scheme);

    private Task<int> DeleteAsync(string userId, string sessionId, CancellationToken cancellationToken) =>
        Sessions().Where(session => session.UserId == userId && session.Name == sessionId)
            .ExecuteDeleteAsync(cancellationToken);

    private static string FormatExpiry(DateTimeOffset instant) =>
        instant.ToUnixTimeMilliseconds().ToString("D13", CultureInfo.InvariantCulture);
}
