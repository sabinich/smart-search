ALTER TABLE analytics_served_results
    DROP CONSTRAINT analytics_served_results_result_group_check,
    ADD CONSTRAINT analytics_served_results_result_group_check
        CHECK (result_group IN ('primary', 'alternatives', 'complements', 'variants', 'bought_together'));
