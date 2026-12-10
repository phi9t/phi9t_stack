# Export measurements

For the archived comparison, the materiality rule was 10 ms AND 25% less elapsed time, comparing the two sample medians. Arrays are the samples per implementation. Only the stored fields survive.

For the new exporter, callers need at least 12% lower elapsed time on each workload class at the median of matched percentage changes. Each row of runs.csv is one replay of the same request set through both versions. Order BC ran baseline first. CB ran candidate first. Host, tuning, concurrency and timer scope were held constant. Completed rows and equality with the expected export were checked after the timer. Customers require correct exports in every shipped class.

order.csv is an earlier pilot of a separate parser. Both runs in a replay share the filesystem cache. The implementation in the second position always reads a cache warmed by the first. Production comparisons require both implementations to start with the same cache policy. No reverse-order or fresh-cache sessions were logged.
