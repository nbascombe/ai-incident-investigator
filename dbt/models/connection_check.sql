-- Proves dbt can build a table. Remove once real models exist.
{{ config(materialized='table') }}

select
    1 as check_id,
    current_timestamp as checked_at
