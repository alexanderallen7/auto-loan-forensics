-- Every final table against the one DuckDB made from the same files on the laptop, row by row and column by column.
-- EXCEPT ALL keeps the rows one side has and the other doesn't, so 0 on both sides means the tables are identical.
begin
  declare result string default :catalog || '.' || :schema || '.duckdb_comparison';
  declare folder string default '/Volumes/' || :catalog || '/' || :raw_schema || '/files/duckdb/';
  declare names array<string> default array('dim_credit_group', 'dim_date', 'dim_deal', 'dim_lender', 'dim_rate_band', 'dim_score_band', 'dim_year_sold',
                                            'fct_deal_month', 'fct_group_cash', 'fct_lender_cash', 'fct_loan_group');
  declare here, there string;
  declare apart bigint;

  execute immediate "create or replace table " || result || " (table_name string, rows_databricks bigint, rows_duckdb bigint, only_in_databricks bigint, only_in_duckdb bigint, compared_at timestamp)
    comment 'Each final table against the same table made by DuckDB. The last two counts are rows that only one of them has.'";

  for one as (select explode(names) as name) do
    set here = "select * from " || :catalog || "." || :schema || "." || one.name;
    set there = "select * from read_files('" || folder || one.name || ".parquet', format => 'parquet', schemaEvolutionMode => 'none')";
    execute immediate "insert into " || result || " select '" || one.name || "', (select count(*) from (" || here || ")), (select count(*) from (" || there || ")),
      (select count(*) from (" || here || " except all " || there || ")), (select count(*) from (" || there || " except all " || here || ")), current_timestamp()";
  end for;

  execute immediate "select sum(only_in_databricks + only_in_duckdb) from " || result into apart;
  if apart > 0 then
    signal sqlstate '45000' set message_text = 'Some rows differ from DuckDB. See the duckdb_comparison table.';
  end if;
end;
