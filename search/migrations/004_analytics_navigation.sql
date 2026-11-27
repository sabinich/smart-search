ALTER TABLE analytics_searches
    DROP CONSTRAINT analytics_searches_status_check,
    ADD CONSTRAINT analytics_searches_status_check
        CHECK (status IN ('ok', 'no_match', 'clarify', 'navigation', 'error'));
