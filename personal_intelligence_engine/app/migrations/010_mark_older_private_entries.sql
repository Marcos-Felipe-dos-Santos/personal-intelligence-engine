-- PIE — Migration 010: entries written with a leading "privado:" before the mark existed.
--
-- The text rule already keeps them away from remote AIs; the mark also hides
-- them from the MCP diary server and its reports.
UPDATE raw_entries
SET metadata_json = json_set(coalesce(metadata_json, '{}'), '$.private', json('true'))
WHERE json_valid(coalesce(metadata_json, '{}'))
  AND (
    ltrim(content, ' *_#>-"''([' || char(9, 10, 13)) LIKE 'privado%'
    OR ltrim(content, ' *_#>-"''([' || char(9, 10, 13)) LIKE 'privada:%'
  );
