using BookKeeper.Api.Database;
using BookKeeper.Api.Shared;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;

namespace BookKeeper.Api.Services;

internal sealed class AccountCredentials(
    UserManager<IdentityUser> userManager,
    ApplicationDbContext database)
{
    public async Task<Result<IdentityUser>> VerifyAsync(
        string email, string password, CancellationToken cancellationToken)
    {
        IdentityUser? user = await userManager.FindByEmailAsync(email);
        if (user is null || !await userManager.CheckPasswordAsync(user, password))
        {
            return Result.Failure<IdentityUser>(
                new Error("Login.InvalidCredentials", "Invalid email or password.", ErrorType.Unauthorized));
        }

        if (!await database.Users.AnyAsync(profile => profile.IdentityId == user.Id, cancellationToken))
        {
            return Result.Failure<IdentityUser>(
                new Error("Login.UserProfileNotFound", "The user profile was not found.", ErrorType.NotFound));
        }

        return user;
    }
}
