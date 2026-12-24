-- The uploaded files as tables, under the names dbt looks for.
create or replace table identifier(:catalog || '.' || :raw_schema || '.deals') comment 'One row per deal, with who sold it, when, its size and the settings read from its reports.' as
select * from read_files('/Volumes/' || :catalog || '/' || :raw_schema || '/files/deals.parquet', format => 'parquet', schemaEvolutionMode => 'none');

create or replace table identifier(:catalog || '.' || :raw_schema || '.loans') comment 'One row per loan, with its terms at the start and what became of it.' as
select * from read_files('/Volumes/' || :catalog || '/' || :raw_schema || '/files/loans/', format => 'parquet', schemaEvolutionMode => 'none');

create or replace table identifier(:catalog || '.' || :raw_schema || '.deal_months') comment "One row per deal and month, as printed in the deal's own report (Form 10-D)." as
select * from read_files('/Volumes/' || :catalog || '/' || :raw_schema || '/files/deal_months.parquet', format => 'parquet', schemaEvolutionMode => 'none');

create or replace table identifier(:catalog || '.' || :raw_schema || '.file_months') comment 'The same months added up from the loan files (Exhibit 102). Month 0 is the cutoff.' as
select * from read_files('/Volumes/' || :catalog || '/' || :raw_schema || '/files/file_months.parquet', format => 'parquet', schemaEvolutionMode => 'none');

create or replace table identifier(:catalog || '.' || :raw_schema || '.forecasts') comment 'What each lender published about losses before the sale (Form 424B).' as
select * from read_files('/Volumes/' || :catalog || '/' || :raw_schema || '/files/forecasts.parquet', format => 'parquet', schemaEvolutionMode => 'none');

create or replace table identifier(:catalog || '.' || :raw_schema || '.forecast_curves') comment 'The published losses by month since the cutoff, as a running share of the pool in ten-millionths.' as
select * from read_files('/Volumes/' || :catalog || '/' || :raw_schema || '/files/forecast_curves.parquet', format => 'parquet', schemaEvolutionMode => 'none');

create or replace table identifier(:catalog || '.' || :raw_schema || '.group_months') comment 'The loan-by-month table added up by deal, month, rate band, score band and subsidy.' as
select * from read_files('/Volumes/' || :catalog || '/' || :raw_schema || '/files/group_months.parquet', format => 'parquet', schemaEvolutionMode => 'none');
