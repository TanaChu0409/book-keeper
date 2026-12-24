using Microsoft.AspNetCore.Diagnostics;

namespace BookKeeper.Api.Middleware;

public sealed class GlobalExceptionHandler(IProblemDetailsService problemDetailsService)
    : IExceptionHandler
{
    public ValueTask<bool> TryHandleAsync(
        HttpContext httpContext,
        Exception exception,
        CancellationToken cancellationToken)
    {
        // Minimal API binding can throw BadHttpRequestException in Development.
        // Preserve its client-error status, but do not expose exception messages or payloads.
        bool clientError = exception is BadHttpRequestException badRequest &&
                           badRequest.StatusCode is >= 400 and < 500;
        int status = clientError
            ? ((BadHttpRequestException)exception).StatusCode
            : StatusCodes.Status500InternalServerError;
        httpContext.Response.StatusCode = status;
        return problemDetailsService.TryWriteAsync(
            new ProblemDetailsContext
            {
                HttpContext = httpContext,
                ProblemDetails = new()
                {
                    Status = status,
                    Title = clientError ? "Invalid request" : "Internal Server Error",
                    Detail = clientError
                        ? "The request could not be processed."
                        : "An error occurred while processing your request. Please try again.",
                }
            });
    }
}
