using Microsoft.Extensions.Diagnostics.HealthChecks;
using Npgsql;

namespace BookKeeper.Api.Health;

internal sealed class PostgreSqlReadinessCheck(IConfiguration configuration) : IHealthCheck
{
    public async Task<HealthCheckResult> CheckHealthAsync(
        HealthCheckContext context,
        CancellationToken cancellationToken = default)
    {
        string? connectionString = configuration.GetConnectionString("Database");
        if (string.IsNullOrWhiteSpace(connectionString))
        {
            return new HealthCheckResult(context.Registration.FailureStatus);
        }

        try
        {
            NpgsqlConnectionStringBuilder settings = new(connectionString)
            {
                Timeout = 2,
                CommandTimeout = 2,
                CancellationTimeout = 500,
                Pooling = false
            };

            await using NpgsqlConnection connection = new(settings.ConnectionString);
            await connection.OpenAsync(cancellationToken);
            await using NpgsqlCommand command = new("SELECT 1", connection);
            object? result = await command.ExecuteScalarAsync(cancellationToken);

            return result is 1
                ? HealthCheckResult.Healthy()
                : new HealthCheckResult(context.Registration.FailureStatus);
        }
        catch (Exception exception) when (
            exception is NpgsqlException or TimeoutException or OperationCanceledException or ArgumentException or InvalidOperationException)
        {
            // Do not expose connection strings, database host names or provider diagnostics.
            return new HealthCheckResult(context.Registration.FailureStatus);
        }
    }
}
