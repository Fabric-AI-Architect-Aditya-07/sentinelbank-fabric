// Loads a TMDL folder with Microsoft's own parser and validates the model (ADR-006).
// No Fabric or Power BI connection. Usage: dotnet run --project tools/validate-tmdl -- <definition folder>
using Microsoft.AnalysisServices.Tabular;

var model = TmdlSerializer.DeserializeDatabaseFromFolder(args[0]).Model;
var result = model.Validate();
foreach (var error in result.Errors)
    Console.Error.WriteLine(error.Message);

Console.WriteLine($"TMDL: {model.Tables.Count} tables, {model.Tables.Sum(t => t.Measures.Count)} measures, " +
                  $"{model.Relationships.Count} relationships, {model.Roles.Count} roles, {result.Errors.Count} errors");
foreach (var role in model.Roles)
    foreach (var table in role.TablePermissions)
        Console.WriteLine($"  {role.Name} | {table.Name} | filter: {(string.IsNullOrEmpty(table.FilterExpression) ? "no" : "yes")} | " +
                          $"hidden columns: {string.Join(", ", table.ColumnPermissions.Where(c => c.MetadataPermission == MetadataPermission.None).Select(c => c.Name))}");
return result.ContainsErrors ? 1 : 0;
