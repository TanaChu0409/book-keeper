using System.Security.Claims;
using BookKeeper.Api.Contracts.Auth;
using BookKeeper.Api.Endpoints;
using BookKeeper.Api.Extensions;
using BookKeeper.Api.Services;
using BookKeeper.Api.Shared;
using FluentValidation;
using FluentValidation.Results;
using MediatR;
using Microsoft.AspNetCore.Antiforgery;
using Microsoft.AspNetCore.Authentication;
using Microsoft.AspNetCore.Identity;

namespace BookKeeper.Api.Features.Auth;

internal static class WebSessionCommands
{
    public sealed record Login(LoginUserRequest Request, ClaimsPrincipal PreviousPrincipal)
        : IRequest<Result<AuthenticationTicket>>;

    public sealed record Register(RegisterUserRequest Request, ClaimsPrincipal PreviousPrincipal)
        : IRequest<Result<AuthenticationTicket>>;

    public sealed record Logout(ClaimsPrincipal Principal) : IRequest;

    internal sealed class Handler(
        AccountCredentials credentials,
        IValidator<LoginUser.Command> loginValidator,
        UserManager<IdentityUser> users,
        WebSession sessions,
        ISender sender)
        : IRequestHandler<Login, Result<AuthenticationTicket>>,
          IRequestHandler<Register, Result<AuthenticationTicket>>,
          IRequestHandler<Logout>
    {
        public async Task<Result<AuthenticationTicket>> Handle(Login command, CancellationToken cancellationToken)
        {
            var login = new LoginUser.Command { Email = command.Request.Email, Password = command.Request.Password };
            ValidationResult validation = await loginValidator.ValidateAsync(login, cancellationToken);
            if (!validation.IsValid)
            {
                return Result.Failure<AuthenticationTicket>(
                    new Error("Login.Validation", validation.ToString(), ErrorType.Validation));
            }

            Result<IdentityUser> authenticated = await credentials.VerifyAsync(login.Email, login.Password, cancellationToken);
            if (authenticated.IsFailure)
            {
                return Result.Failure<AuthenticationTicket>(authenticated.Error);
            }

            return await sessions.StartAsync(authenticated.Value, command.PreviousPrincipal, cancellationToken);
        }

        public async Task<Result<AuthenticationTicket>> Handle(Register command, CancellationToken cancellationToken)
        {
            RegisterUserRequest request = command.Request;
            Result<RegisterUser.Registration> registered = await sender.Send(new RegisterUser.Command
            {
                Email = request.Email,
                Name = request.Name,
                Password = request.Password,
                ConfirmPassword = request.ConfirmPassword,
                IssueBearerTokens = false,
            }, cancellationToken);
            if (registered.IsFailure)
            {
                return Result.Failure<AuthenticationTicket>(registered.Error);
            }

            IdentityUser? user = await users.FindByIdAsync(registered.Value.IdentityId);
            if (user is null)
            {
                return Result.Failure<AuthenticationTicket>(
                    new Error("Register.IdentityNotFound", "The account could not be signed in.", ErrorType.Problem));
            }

            return await sessions.StartAsync(user, command.PreviousPrincipal, cancellationToken);
        }

        public Task Handle(Logout command, CancellationToken cancellationToken) =>
            sessions.RevokeAsync(command.Principal, cancellationToken);
    }
}

public sealed class WebSessionEndpoints : IEndpoint
{
    internal const string Path = "/api/web/session";
    internal const string CsrfHeader = "X-BookKeeper-CSRF";
    internal sealed class RequiresCsrf;

    public void MapEndpoints(IEndpointRouteBuilder app)
    {
        RouteGroupBuilder group = app.MapGroup(Path).WithTags(Tags.Auth);

        group.MapGet("/csrf", (HttpContext context, IAntiforgery antiforgery) =>
            Results.Ok(new { antiforgery.GetAndStoreTokens(context).RequestToken }))
            .AllowAnonymous();

        group.MapPost("/login", async (LoginUserRequest request, HttpContext context, ISender sender, CancellationToken ct) =>
            ToSignIn(await sender.Send(new WebSessionCommands.Login(request, context.User), ct)))
            .AllowAnonymous()
            .WithMetadata(new RequiresCsrf());

        group.MapPost("/register", async (RegisterUserRequest request, HttpContext context, ISender sender, CancellationToken ct) =>
            ToSignIn(await sender.Send(new WebSessionCommands.Register(request, context.User), ct)))
            .AllowAnonymous()
            .WithMetadata(new RequiresCsrf());

        group.MapPost("/logout", async (HttpContext context, ISender sender, CancellationToken ct) =>
        {
            await sender.Send(new WebSessionCommands.Logout(context.User), ct);
            await context.SignOutAsync(WebSession.Scheme);
            return Results.NoContent();
        })
        .RequireAuthorization(policy => policy.AddAuthenticationSchemes(WebSession.Scheme).RequireAuthenticatedUser())
        .WithMetadata(new RequiresCsrf());
    }

    private static IResult ToSignIn(Result<AuthenticationTicket> result) =>
        result.Match(ticket => Results.SignIn(ticket.Principal, ticket.Properties, ticket.AuthenticationScheme),
            ApiResults.Problem);
}
