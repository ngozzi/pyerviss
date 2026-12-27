# API reference

All public functions are available from the top-level package:

```python
import pyerviss as pv
```

## Querying

```{eval-rst}
.. autofunction:: pyerviss.get_ili
.. autofunction:: pyerviss.get_ari
.. autofunction:: pyerviss.get_sari
.. autofunction:: pyerviss.get_data
```

## Positivity

```{eval-rst}
.. autofunction:: pyerviss.get_positivity
.. autofunction:: pyerviss.get_detections
```

## Past vintages

Pass `as_of` to any query function above to get data as ECDC published it on a past
date; see {doc}`vintages`.

```{eval-rst}
.. autofunction:: pyerviss.list_vintages
```

## Reporting delays

How values fill in and change after they are first published; see {doc}`delays`.

```{eval-rst}
.. autofunction:: pyerviss.get_triangle
.. autofunction:: pyerviss.summarize_delays
```

## Plotting

Requires matplotlib: `pip install "pyerviss[plot]"`.

```{eval-rst}
.. autofunction:: pyerviss.plot_seasons
.. autofunction:: pyerviss.plot_triangle
.. autofunction:: pyerviss.plot_delays
```

## Derived columns

```{eval-rst}
.. autofunction:: pyerviss.add_season_week
.. autofunction:: pyerviss.add_positivity_ci
```

## Discovering data

```{eval-rst}
.. autofunction:: pyerviss.coverage
.. autofunction:: pyerviss.list_countries
.. autofunction:: pyerviss.list_seasons
.. autofunction:: pyerviss.latest_week
```

## Cache

```{eval-rst}
.. autofunction:: pyerviss.update_data
.. autofunction:: pyerviss.clear_cache
```

## Exceptions

All exceptions derive from {class}`~pyerviss.exceptions.PyERVISSError`.

```{eval-rst}
.. automodule:: pyerviss.exceptions
   :members:
   :show-inheritance:
```

## Lower level

These are not needed for normal use.

```{eval-rst}
.. autofunction:: pyerviss.data_loader.get_metadata
.. autofunction:: pyerviss.data_loader.load_csv
.. autofunction:: pyerviss.data_loader.fetch_file
.. autofunction:: pyerviss.cache.get_cache_dir
```

### Weeks and seasons

```{eval-rst}
.. automodule:: pyerviss.utils
   :members:
```
