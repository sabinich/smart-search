CREATE INDEX analytics_events_recent_primary_click
    ON analytics_events (received_at DESC, offer_id, search_id)
    WHERE event_type = 'click' AND result_group = 'primary';
