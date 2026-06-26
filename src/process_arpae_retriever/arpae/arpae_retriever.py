import os
import json
import datetime
import requests

import numpy as np
import pandas as pd
import geopandas as gpd
from shapely.geometry import Point

from ..cli.module_log import Logger
from ..utils import filesystem, module_s3
from ..utils.status_exception import StatusException
from ..utils.filesystem import tempdir
from ..utils.strings import string_to_int_id


class _ArpaeRetriever():
    """
    Class to retrieve realtime data from ARPAE OpenData services.
    """

    name = 'ArpaeRetrieverProcessor'

    dataset_name = 'ARPAE_realtime'

    _data_provider_service_meteo = 'https://dati-simc.arpae.it/opendata/osservati/meteo/realtime/realtime.jsonl'
    _data_provider_service_river = 'https://dati-simc.arpae.it/opendata/osservati/portata_istantanea/portata_istantanea.json'

    # if ARPAE_PROCESSOR_MODE use tempdir else use current working directory
    _tmp_data_folder = tempdir(f'{name}_tmp') if os.getenv('ARPAE_PROCESSOR_MODE') == "lambda" else os.path.join(os.getcwd(), f'{name}_tmp')

    info_dict_code2name = {
        'B01019': 'station_name',
        'B01194': 'report_mnemonic',
        'B07030': 'station_height',

        'B05001': 'latitude',
        'B06001': 'longitude',

        'B04001': 'year',
        'B04002': 'month',
        'B04003': 'day',
        'B04004': 'hour',
        'B04005': 'minute',
        'B04006': 'second',
    }
    info_dict_name2code = {v: k for k, v in info_dict_code2name.items()}

    var_dict_code2name = {
        'B13011': 'total_precipitation',

        'B13215': 'river_level',
        'B13226': 'river_discharge',  # unica a trovarsi in _data_provider_service_river

        'B22037': 'tidal_national_ref',

        'B22070': 'wave_height_significative',
        'B22073': 'wave_height_max',
        'B22001': 'wave_direction',

        'B11001': 'wind_direction',
        'B11002': 'wind_speed',
    }
    var_dict_name2code = {v: k for k, v in var_dict_code2name.items()}
    var_dict_code2name_cumsum = {
        'B13011__CUMSUM': 'total_precipitation_cumsum',
        'B13226__CUMSUM': 'river_discharge_cumsum'
    }

    def __init__(self):
        if not os.path.exists(self._tmp_data_folder):
            os.makedirs(self._tmp_data_folder)


    # REGION: [ Argument validation ] ----------------------------------------

    def argument_validation(self, **kwargs):
        """
        Validate the arguments passed to the retriever.
        """

        variable_codes = kwargs.get('variable_codes', None)
        station_names = kwargs.get('station_names', None)
        lat_range = kwargs.get('lat_range', None)
        long_range = kwargs.get('long_range', None)
        time_range = kwargs.get('time_range', None)
        time_start = time_range[0] if type(time_range) in [list, tuple] else time_range
        time_end = time_range[1] if type(time_range) in [list, tuple] else None
        strict_time_range = kwargs.get('strict_time_range', False)
        out_format = kwargs.get('out_format', None)
        bucket_destination = kwargs.get('bucket_destination', None)
        out = kwargs.get('out', None)

        if variable_codes is None:
            raise StatusException(StatusException.INVALID, 'variable_codes parameter is required')
        if type(variable_codes) is not list:
            raise StatusException(StatusException.INVALID, 'variable_codes parameter must be a list')
        if len(variable_codes) < 1:
            raise StatusException(StatusException.INVALID, 'variable_codes parameter must be a list of at least 1 element')
        if not all([type(x) is str for x in variable_codes]):
            raise StatusException(StatusException.INVALID, 'variable_codes parameter must be a list of strings')
        if not all([var_code in self.var_dict_code2name for var_code in variable_codes]):
            raise StatusException(StatusException.INVALID, 'variable_codes parameter must be a list of valid variable codes')

        if station_names is not None:
            if type(station_names) is not dict:
                raise StatusException(StatusException.INVALID, 'station_names parameter must be a dictionary')
            if not all([k in self.var_dict_code2name for k in station_names.keys()]):
                raise StatusException(StatusException.INVALID, 'station_names parameter keys must be valid variable codes')
            if not all([type(v) is list for v in station_names.values()]):
                raise StatusException(StatusException.INVALID, 'station_names parameter values must be lists')
            if not all([all([type(x) is str for x in v]) for v in station_names.values()]):
                raise StatusException(StatusException.INVALID, 'station_names parameter values must be lists of strings')

        if lat_range is not None:
            if type(lat_range) is not list or len(lat_range) != 2:
                raise StatusException(StatusException.INVALID, 'lat_range must be a list of 2 elements')
            if type(lat_range[0]) not in [int, float] or type(lat_range[1]) not in [int, float]:
                raise StatusException(StatusException.INVALID, 'lat_range elements must be float')
            if lat_range[0] < -90 or lat_range[0] > 90 or lat_range[1] < -90 or lat_range[1] > 90:
                raise StatusException(StatusException.INVALID, 'lat_range elements must be in the range [-90, 90]')
            if lat_range[0] > lat_range[1]:
                raise StatusException(StatusException.INVALID, 'lat_range[0] must be less than lat_range[1]')

        if long_range is not None:
            if type(long_range) is not list or len(long_range) != 2:
                raise StatusException(StatusException.INVALID, 'long_range must be a list of 2 elements')
            if type(long_range[0]) not in [int, float] or type(long_range[1]) not in [int, float]:
                raise StatusException(StatusException.INVALID, 'long_range elements must be float')
            if long_range[0] < -180 or long_range[0] > 180 or long_range[1] < -180 or long_range[1] > 180:
                raise StatusException(StatusException.INVALID, 'long_range elements must be in the range [-180, 180]')
            if long_range[0] > long_range[1]:
                raise StatusException(StatusException.INVALID, 'long_range[0] must be less than long_range[1]')

        if time_start is None:
            raise StatusException(StatusException.INVALID, 'Cannot process without a time valued')
        if type(time_start) is not str:
            raise StatusException(StatusException.INVALID, 'time_start must be a string')
        try:
            time_start = datetime.datetime.fromisoformat(time_start)
        except ValueError:
            raise StatusException(StatusException.INVALID, 'time_start must be a valid datetime iso-format string')

        if time_end is not None:
            if type(time_end) is not str:
                raise StatusException(StatusException.INVALID, 'time_end must be a string')
            try:
                time_end = datetime.datetime.fromisoformat(time_end)
            except ValueError:
                raise StatusException(StatusException.INVALID, 'time_end must be a valid datetime iso-format string')
            if time_start > time_end:
                raise StatusException(StatusException.INVALID, 'time_start must be less than time_end')

        if strict_time_range is not None:
            if type(strict_time_range) is not bool:
                raise StatusException(StatusException.INVALID, 'strict_time_range must be a boolean')

        if out_format is not None:
            if type(out_format) is not str:
                raise StatusException(StatusException.INVALID, 'out_format must be a string or null')
            if out_format not in ['geojson', 'dataframe']:
                raise StatusException(StatusException.INVALID, 'out_format must be one of ["geojson", "dataframe"]')

        if bucket_destination is not None:
            if type(bucket_destination) is not str:
                raise StatusException(StatusException.INVALID, 'bucket_destination must be a string')
            if not bucket_destination.startswith('s3://'):
                raise StatusException(StatusException.INVALID, 'bucket_destination must start with "s3://"')

        if out is not None:
            if type(out) is not str:
                raise StatusException(StatusException.INVALID, 'out must be a string')
            dirname, _ = os.path.split(out)
            if dirname != '' and not os.path.exists(dirname):
                os.makedirs(dirname)

        return {
            'variable_codes': variable_codes,
            'station_names': station_names,
            'lat_range': lat_range,
            'long_range': long_range,
            'time_start': time_start,
            'time_end': time_end,
            'strict_time_range': strict_time_range,
            'out_format': out_format,
            'bucket_destination': bucket_destination,
            'out': out,
        }


    # REGION: [ Data retrieval and parsing ] ---------------------------------

    def request_arape_data(self, service_provider, out_file):
        try:
            response = requests.get(service_provider)
            response.raise_for_status()
            with open(out_file, "w", encoding="utf-8") as file:
                file.write(response.text)
        except requests.exceptions.RequestException as e:
            Logger.error(f"Error downloading file from {service_provider}: {e}")
            raise StatusException(StatusException.ERROR, f"Error downloading data from {service_provider}: {e}")
        with open(out_file, "r", encoding="utf-8") as json_file:
            records = [json.loads(jl) for jl in json_file]
        return records


    def parse_arpae_data(self, arpae_data):
        # Process info data part (data array at index 0)
        df_infos = pd.DataFrame([record['data'][0]['vars'] for record in arpae_data for _ in range(len(record['data']) - 1)])

        missing_info_codes = [info_code for info_code in list(self.info_dict_code2name.keys()) if info_code not in df_infos.columns]
        present_info_codes = [info_code for info_code in list(self.info_dict_code2name.keys()) if info_code not in missing_info_codes]

        df_infos = df_infos[[info_code for info_code in present_info_codes]]

        for info_code in present_info_codes:
            df_infos[info_code] = df_infos[info_code].apply(
                lambda value:
                    value['v'] if value is not None and type(value) is dict and 'v' in value
                    else value if value is not None
                    else None
            )

        # Process variables data part (data array from index 1 to end)
        var_deafult_codes = ['timerange', 'level']
        df_vars = pd.DataFrame([v['vars'] | {v_default: v[v_default] for v_default in var_deafult_codes} for record in arpae_data for v in record['data'][1:]])

        missing_var_codes = [var_code for var_code in list(self.var_dict_code2name.keys()) if var_code not in df_vars.columns]
        present_var_codes = [var_code for var_code in list(self.var_dict_code2name.keys()) if var_code not in missing_var_codes]

        df_vars = df_vars[[var_code for var_code in present_var_codes] + var_deafult_codes]

        for var_code in present_var_codes:
            df_vars[var_code] = df_vars[var_code].apply(
                lambda value:
                    value['v'] if value is not None and type(value) is dict and 'v' in value
                    else value if value is not None
                    else None
            )

        # Concat
        df = pd.concat((df_infos, df_vars), axis=1)
        # Setting datetime
        df['date_time'] = df.apply(
            lambda record: datetime.datetime(
                record[self.info_dict_name2code['year']],
                record[self.info_dict_name2code['month']],
                record[self.info_dict_name2code['day']],
                record[self.info_dict_name2code['hour']],
                record[self.info_dict_name2code['minute']],
                record[self.info_dict_name2code['second']]
            ), axis=1
        )
        df = df.drop([
            self.info_dict_name2code['year'],
            self.info_dict_name2code['month'],
            self.info_dict_name2code['day'],
            self.info_dict_name2code['hour'],
            self.info_dict_name2code['minute'],
            self.info_dict_name2code['second']
        ], axis=1)
        # Create geometry
        df['geometry'] = df.apply(
            lambda record: Point(
                record[self.info_dict_name2code['longitude']],
                record[self.info_dict_name2code['latitude']]
            ), axis=1
        )
        # To GeoDataFrame
        gdf = gpd.GeoDataFrame(df, geometry='geometry', crs='EPSG:4326')
        return gdf


    def join_arpae_data(self, arpae_meteo_gdf, arpae_river_gdf):
        arpae_meteo_gdf['level_key'] = arpae_meteo_gdf['level'].apply(lambda v: '_'.join([str(x) for x in v]))
        arpae_meteo_gdf['timerange_key'] = arpae_meteo_gdf['timerange'].apply(lambda v: '_'.join([str(x) for x in v]))

        arpae_river_gdf['level_key'] = arpae_river_gdf['level'].apply(lambda v: '_'.join([str(x) for x in v]))
        arpae_river_gdf['timerange_key'] = arpae_river_gdf['timerange'].apply(lambda v: '_'.join([str(x) for x in v]))

        # full outer join inclusivo
        arpae_gdf = arpae_meteo_gdf.merge(
            arpae_river_gdf,
            on=[
                self.info_dict_name2code['station_name'],
                self.info_dict_name2code['report_mnemonic'],
                'date_time',
                'timerange_key',
                'level_key',
                'geometry'
            ],
            how='outer',
            suffixes=('', '_gdf2')
        )

        columns_to_update = [col for col in arpae_river_gdf.columns if col in arpae_meteo_gdf.columns]
        for col in columns_to_update:
            col_gdf2 = f"{col}_gdf2"
            if col_gdf2 in arpae_gdf.columns:
                arpae_gdf[col] = arpae_gdf[col].combine_first(arpae_gdf[f"{col}_gdf2"])

        columns_to_drop = [col for col in arpae_gdf.columns if col.endswith('_gdf2')] + ['level_key', 'timerange_key']
        arpae_gdf = arpae_gdf.drop(columns=columns_to_drop)

        return arpae_gdf


    def download_arape_data(self, variable_codes):
        arpae_meteo_gdf, arpae_river_gdf = None, None
        if len([var_code for var_code in variable_codes if var_code != self.var_dict_name2code['river_discharge']]) > 0:  # meteo data
            arpae_meteo_data = self.request_arape_data(self._data_provider_service_meteo, os.path.join(self._tmp_data_folder, 'arpae_meteo_data.json'))
            arpae_meteo_gdf = self.parse_arpae_data(arpae_meteo_data)
        if self.var_dict_name2code['river_discharge'] in variable_codes:  # river data
            arpae_river_data = self.request_arape_data(self._data_provider_service_river, os.path.join(self._tmp_data_folder, 'arpae_river_data.json'))
            arpae_river_gdf = self.parse_arpae_data(arpae_river_data)
        if arpae_meteo_gdf is not None and arpae_river_gdf is not None:
            arpae_gdf = self.join_arpae_data(arpae_meteo_gdf, arpae_river_gdf)
            return arpae_gdf
        elif arpae_meteo_gdf is not None:
            return arpae_meteo_gdf
        elif arpae_river_gdf is not None:
            return arpae_river_gdf


    def ping_variables_avaliable_datetime(self, arpae_geodataframe, variable_codes, time_end):
        avaliable_variable_codes = []
        for var_code in variable_codes:
            if var_code in arpae_geodataframe.columns:
                gdf_var = arpae_geodataframe[arpae_geodataframe[var_code].notnull()]
                if not gdf_var.empty and gdf_var.date_time.max() >= time_end:
                    avaliable_variable_codes.append(var_code)
        return avaliable_variable_codes


    def process_arpae_data_variables(self, arpae_gdf, variable_codes):
        def arpae_subset_by_var_name(gdf, var_code):
            arpae_subset = gdf[gdf[var_code].notnull()]
            arpae_subset = arpae_subset.drop(columns=[vc for vc in list(self.var_dict_code2name.keys()) if vc != var_code and vc in gdf.columns])
            arpae_subset = arpae_subset.sort_values(by=['geometry', 'date_time'])
            return arpae_subset

        arape_variables_geodataframes = {}
        for var_code in variable_codes:
            if var_code in self.var_dict_code2name:
                if var_code in arpae_gdf.columns:

                    gdf_var = arpae_subset_by_var_name(arpae_gdf, var_code)
                    if self.var_dict_code2name[var_code] == 'total_precipitation':  # B13011
                        data_var = gdf_var[gdf_var.timerange.apply(lambda trv: trv == [1, 0, 900])]  # cumulative data every 15 minutes
                        data_var[f'{var_code}__CUMSUM'] = data_var.groupby('geometry')[var_code].cumsum()
                    elif self.var_dict_code2name[var_code] == 'river_level':  # B13215
                        data_var = gdf_var[gdf_var.timerange.apply(lambda trv: trv == [254, 0, 0])]  # istantaneous data (every 15 or 30 minutes)
                    elif self.var_dict_code2name[var_code] == 'river_discharge':  # B13226
                        data_var = gdf_var[gdf_var.timerange.apply(lambda trv: trv == [254, 0, 0])]  # istantaneous data (every 15 or 30 minutes)
                        data_var[f'{var_code}__CUMSUM'] = data_var.groupby('geometry')[var_code].cumsum()
                    elif self.var_dict_code2name[var_code] == 'tidal_national_ref':  # B22037
                        data_var = gdf_var[gdf_var.timerange.apply(lambda trv: trv == [0, 0, 600])]  # average data every 10 minutes
                    elif self.var_dict_code2name[var_code] == 'wave_height_significative':  # B22070
                        data_var = gdf_var[gdf_var.timerange.apply(lambda trv: trv == [0, 0, 1800])]  # average data every 30 minutes
                    elif self.var_dict_code2name[var_code] == 'wave_height_max':  # B22073
                        data_var = gdf_var[gdf_var.timerange.apply(lambda trv: trv == [0, 0, 1800])]  # average data every 30 minutes
                    elif self.var_dict_code2name[var_code] == 'wave_direction':  # B22001
                        data_var = gdf_var[gdf_var.timerange.apply(lambda trv: trv == [0, 0, 1800])]  # average data every 30 minutes
                    elif self.var_dict_code2name[var_code] == 'wind_direction':  # B11001
                        data_var = gdf_var[gdf_var.timerange.apply(lambda trv: trv == [254, 0, 0])]  # istantaneous data (every 30 minutes)
                    elif self.var_dict_code2name[var_code] == 'wind_speed':  # B11002
                        data_var = gdf_var[gdf_var.timerange.apply(lambda trv: trv == [254, 0, 0])]  # istantaneous data (every 30 minutes)

                    arape_variables_geodataframes[var_code] = data_var
                else:
                    Logger.warning(f"Variable code {var_code} not found in arpae data")
                    arape_variables_geodataframes[var_code] = None
            else:
                Logger.warning(f"Variable code {var_code} not listed in variable codes")
                arape_variables_geodataframes[var_code] = None

        return arape_variables_geodataframes


    def create_var_stations_geojson(self, variable_geodataframes):
        variable_geojson_filepaths = {}
        for var_code, dataset in variable_geodataframes.items():
            if dataset is not None and not dataset.empty:
                gdf_var = dataset.copy()
                features = []
                gdf_gr_st = gdf_var.groupby(self.info_dict_name2code['station_name'])
                for idx, (station, station_gdf) in enumerate(gdf_gr_st):
                    feature = {
                        "id": string_to_int_id(station),  # INFO: Base62 conversion (biunivocal relation)
                        "type": "Feature",
                        "geometry": {
                            "type": "Point",
                            "coordinates": [
                                station_gdf[self.info_dict_name2code['longitude']].iloc[0],
                                station_gdf[self.info_dict_name2code['latitude']].iloc[0],
                            ]
                        },
                        "properties": {
                            self.info_dict_name2code['station_name']: station,
                            self.info_dict_name2code['report_mnemonic']: station_gdf[self.info_dict_name2code['report_mnemonic']].iloc[0],
                            self.info_dict_name2code['station_height']: station_gdf[self.info_dict_name2code['station_height']].iloc[0],
                            var_code: station_gdf.apply(lambda row: [row['date_time'].isoformat(), row[var_code]], axis=1).to_list()
                        }
                    }
                    features.append(feature)
                station_geojson = {
                    "type": "FeatureCollection",
                    "features": features,
                    'metadata': {
                        'field': [meta for meta in self.build_metadata() if meta['@name'] in self.info_dict_code2name or meta['@name'] == var_code]
                    },
                    'crs': self.build_crs()
                }
                station_geojson_filename = filesystem.normpath(f'{self.dataset_name}__{var_code}__{gdf_var.date_time.max().isoformat()}.geojson')
                station_geojson_filepath = os.path.join(self._tmp_data_folder, station_geojson_filename)
                with open(station_geojson_filepath, 'w') as f:
                    json.dump(station_geojson, f)
                variable_geojson_filepaths[var_code] = station_geojson_filepath
        return variable_geojson_filepaths


    def arpae_variable_query_geodataframes(self, variable_geodataframes, lat_range, long_range, time_range, station_names=None):
        def geodataframe_query(geodataframe, lat_range, lon_range, time_range):
            query = geodataframe
            if lon_range is not None:
                query = query[(query.geometry.x >= lon_range[0]) & (query.geometry.x <= lon_range[1])]
            if lat_range is not None:
                query = query[(query.geometry.y >= lat_range[0]) & (query.geometry.y <= lat_range[1])]
            if time_range is not None and time_range[0] is not None and time_range[1] is not None:
                query = query[(query.date_time >= time_range[0]) & (query.date_time <= time_range[1])]
            return query

        variable_query_geodataframes = {}
        for var_code, geodataframe in variable_geodataframes.items():
            if geodataframe is not None:
                # Filter by lat, long, time ranges
                query_geodataframe = geodataframe_query(geodataframe, lat_range, long_range, time_range)
                # Filter by station names
                if station_names is not None and var_code in station_names and len(station_names[var_code]) > 0:
                    var_code_station_names = [v.lower() for v in station_names[var_code]]
                    query_geodataframe = query_geodataframe[query_geodataframe[self.info_dict_name2code['station_name']].str.lower().isin(var_code_station_names)]
                variable_query_geodataframes[var_code] = query_geodataframe
            else:
                variable_query_geodataframes[var_code] = None
        return variable_query_geodataframes


    def arpae_variable_geodataframes_to_out_format(self, variable_geodataframes, out_format):
        if out_format == 'geojson':
            variables = [var for var in list(variable_geodataframes.keys()) if variable_geodataframes[var] is not None]
            tmp_dfs = {}
            for var_code in variables:
                df = variable_geodataframes[var_code].copy()
                df['level'] = df['level'].apply(lambda lvl: '_'.join([str(v) for v in lvl]))
                df['timerange'] = df['timerange'].apply(lambda tr: '_'.join([str(v) for v in tr]))
                df['date_time'] = df['date_time'].apply(lambda dt: dt.isoformat())
                tmp_dfs[var_code] = df
            merged_df = tmp_dfs[variables[0]]
            for var_code in variables[1:]:
                merged_df = merged_df.merge(
                    tmp_dfs[var_code], how='outer',
                    on=[
                        self.info_dict_name2code['station_name'],
                        self.info_dict_name2code['report_mnemonic'],
                        self.info_dict_name2code['station_height'],
                        self.info_dict_name2code['latitude'],
                        self.info_dict_name2code['longitude'],
                        'geometry',
                        'level',
                        'timerange',
                        'date_time'
                    ],
                    suffixes=('', '_')
                )
            df_g_stations = merged_df.groupby(self.info_dict_name2code['station_name'])
            feature_collection = []
            for st_idx, (st, df_st) in enumerate(df_g_stations):
                nan_cols = df_st.columns[df_st.isna().all()]
                df_st = df_st.drop(columns=nan_cols)
                feature = {
                    "id": st_idx,
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [
                            df_st[self.info_dict_name2code['longitude']].iloc[0],
                            df_st[self.info_dict_name2code['latitude']].iloc[0]
                        ]
                    },
                    "properties": {
                        self.info_dict_name2code['station_name']: st,
                        self.info_dict_name2code['report_mnemonic']: df_st[self.info_dict_name2code['report_mnemonic']].iloc[0],
                        self.info_dict_name2code['station_height']: df_st[self.info_dict_name2code['station_height']].iloc[0],
                        ** {
                            var_code: [(dt, val) for dt, val in list(zip(df_st['date_time'], df_st[var_code])) if not (np.isnan(val) or val is None)] if var_code in df_st.columns and not df_st[var_code].isna().all() else None
                            for var_code in variables
                        }
                    }
                }
                feature_collection.append(feature)
            return feature_collection
        else:
            variable_out_formatted_geodataframes = {}
            for var_code, geodataframe in variable_geodataframes.items():
                if geodataframe is not None:
                    df = geodataframe.copy()
                    df['date_time'] = df['date_time'].dt.strftime('%Y-%m-%dT%H:%M:%S')
                    variable_out_formatted_geodataframes[var_code] = df.to_csv(sep=';', index=False, header=True)
                else:
                    variable_out_formatted_geodataframes[var_code] = None
            return variable_out_formatted_geodataframes


    # REGION: [ Metadata ] ---------------------------------------------------

    def build_metadata(self):
        info_metadata = [
            {
                "@name": self.info_dict_name2code['station_name'],
                "@alias": "station_name"
            },
            {
                "@name": self.info_dict_name2code['report_mnemonic'],
                "@alias": "report_mnemonic"
            },
            {
                "@name": self.info_dict_name2code['station_height'],
                "@alias": "station_height"
            }
        ]
        variable_metadata = [
            {
                '@name': self.var_dict_name2code['total_precipitation'],
                '@alias': 'total_precipitation',
                '@unit': 'mm',
                '@type': 'rainfall'
            },
            {
                '@name': self.var_dict_name2code['river_level'],
                '@alias': 'river_level',
                '@unit': 'm',
                '@type': 'level'
            },
            {
                '@name': self.var_dict_name2code['river_discharge'],
                '@alias': 'river_discharge',
                '@unit': 'm**3/s',
                '@type': 'discharge'
            },
            {
                '@name': self.var_dict_name2code['tidal_national_ref'],
                '@alias': 'tidal_national_ref',
                '@unit': 'm',
                '@type': 'tidal'
            },
            {
                '@name': self.var_dict_name2code['wave_height_significative'],
                '@alias': 'wave_height_significative',
                '@unit': 'm',
                '@type': 'tidal'
            },
            {
                '@name': self.var_dict_name2code['wave_height_max'],
                '@alias': 'wave_height_max',
                '@unit': 'm',
                '@type': 'tidal'
            },
            {
                '@name': self.var_dict_name2code['wave_direction'],
                '@alias': 'wave_direction',
                '@unit': 'degree',
                '@type': 'wave_direction'
            },
            {
                '@name': self.var_dict_name2code['wind_direction'],
                '@alias': 'wind_direction',
                '@unit': 'degree',
                '@type': 'wind_direction'
            },
            {
                '@name': self.var_dict_name2code['wind_speed'],
                '@alias': 'wind_speed',
                '@unit': 'm/s',
                '@type': 'wind_speed'
            }
        ]
        field_metadata = info_metadata + variable_metadata
        return field_metadata

    def build_crs(self):
        return {
            "type": "name",
            "properties": {
                "name": "urn:ogc:def:crs:OGC:1.3:CRS84"  # REF: https://gist.github.com/sgillies/1233327 lines 256:271
            }
        }


    # REGION: [ Run ] --------------------------------------------------------

    def run(
        self,
        variable_codes=None,
        station_names=None,
        lat_range=None,
        long_range=None,
        time_range=None,
        strict_time_range=False,
        out_format=None,
        bucket_destination=None,
        out=None,
        **kwargs
    ):
        """
        Run the ARPAE Retriever.
        """

        try:

            # DOC: Validate the arguments
            validated_args = self.argument_validation(
                variable_codes=variable_codes,
                station_names=station_names,
                lat_range=lat_range,
                long_range=long_range,
                time_range=time_range,
                strict_time_range=strict_time_range,
                out_format=out_format,
                bucket_destination=bucket_destination,
                out=out,
            )
            variable_codes = validated_args['variable_codes']
            station_names = validated_args['station_names']
            lat_range = validated_args['lat_range']
            long_range = validated_args['long_range']
            time_start = validated_args['time_start']
            time_end = validated_args['time_end']
            strict_time_range = validated_args['strict_time_range']
            out_format = validated_args['out_format']
            bucket_destination = validated_args['bucket_destination']
            out = validated_args['out']
            Logger.debug(f"Running ARPAE Retriever with parameters: {validated_args}")

            # DOC: Retrieve data from ARPAE
            arpae_geodataframe = self.download_arape_data(variable_codes)
            Logger.debug("Retrieved ARPAE data")

            # DOC: Check if data is available
            if strict_time_range:
                avaliable_variable_codes = self.ping_variables_avaliable_datetime(arpae_geodataframe, variable_codes, time_end)
                if len(avaliable_variable_codes) == 0:
                    raise StatusException(StatusException.SKIPPED, 'No data available for the requested time range')
                unvaliable_variable_codes_info = {'unvaliable_variable_codes': [var_code for var_code in variable_codes if var_code not in avaliable_variable_codes]}
            else:
                avaliable_variable_codes = variable_codes
                unvaliable_variable_codes_info = {}

            # DOC: Aggregate all datasets
            arpae_variable_geodataframes = self.process_arpae_data_variables(arpae_geodataframe, avaliable_variable_codes)

            # DOC: Query based on spatio-temporal range
            arpae_variable_query_geodataframes = self.arpae_variable_query_geodataframes(arpae_variable_geodataframes, lat_range, long_range, [time_start, time_end], station_names)

            # DOC: Generate station geojson files
            var_station_geojson_filepaths = self.create_var_stations_geojson(arpae_variable_query_geodataframes)

            # DOC: Upload to S3 if a bucket destination is provided
            var_station_geojson_s3_uris = {}
            if bucket_destination is not None:
                for var_code, geojson_filepath in var_station_geojson_filepaths.items():
                    bucket_uri = f'{bucket_destination}/{var_code}/{os.path.basename(geojson_filepath)}'
                    upload_status = module_s3.s3_upload(geojson_filepath, bucket_uri)
                    if not upload_status:
                        raise StatusException(StatusException.ERROR, f"Failed to upload data to bucket {bucket_uri}")
                    var_station_geojson_s3_uris[var_code] = bucket_uri
                    Logger.debug(f"Data stored in bucket: {bucket_uri}")

            # DOC: Prepare output datasets
            out_data = dict()
            if out_format is not None:
                arpae_variable_out = self.arpae_variable_geodataframes_to_out_format(arpae_variable_query_geodataframes, out_format)
                if out_format == 'geojson':
                    out_data = {
                        "type": "FeatureCollection",
                        "features": arpae_variable_out
                    }
                else:
                    out_data = {'geodataframes': arpae_variable_out}
                out_data['metadata'] = {
                    'field': self.build_metadata()
                }
                out_data['crs'] = self.build_crs()

                # DOC: Write the output to file if requested
                if out is not None:
                    with open(out, 'w') as f:
                        json.dump(out_data, f)
                    Logger.debug(f"Output written to {out}")

            outputs = {
                'status': 'OK',
                **({'s3_uris': var_station_geojson_s3_uris} if bucket_destination is not None else {}),
                **({'filepath': out} if out is not None else {}),
                **unvaliable_variable_codes_info,
                **out_data
            }
            Logger.debug("Outputs prepared")

            # DOC: Clean up temporary data folder
            filesystem.garbage_folders(self._tmp_data_folder)
            Logger.debug(f'Cleaned up temporary data folder: {self._tmp_data_folder}')

            return outputs

        except Exception as ex:
            # DOC: Clean up temporary data folder and forward exception
            filesystem.garbage_folders(self._tmp_data_folder)
            Logger.debug(f'Cleaned up temporary data folder: {self._tmp_data_folder} before raising exception')
            raise ex
