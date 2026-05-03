import pandas as pd
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

def parse_file(file_path, max_rows=None):
    try:
        df = pd.read_excel(file_path, engine='openpyxl', header=None)
        logger.info(f"Loaded Excel file: {file_path}, rows: {len(df)}")

        expected_columns = {
            'Day': 0,           
            'Month': 1,         
            'Year': 2,          
            'Time': 'Время (GMT+0)',
            'Azimuth': 'Азимут (град)',
            'Elevation': 'Угол места (град)'
        }

        headers = df.iloc[0].values
        df = df[1:].reset_index(drop=True)  
        logger.info(f"Headers: {headers}")

        missing_cols = [name for name, col in expected_columns.items() if name in ['Time', 'Azimuth', 'Elevation'] and col not in headers]
        if missing_cols:
            raise ValueError(f"Missing required columns: {', '.join(missing_cols)}")

        header_indices = {col: idx for idx, col in enumerate(headers)}
        for name in ['Time', 'Azimuth', 'Elevation']:
            expected_columns[name] = header_indices[expected_columns[name]]

        current_datetime = datetime.now()
        current_date = current_datetime.date()
        
        data_list = []

        for idx, row in df.iterrows():
            if max_rows is not None and idx >= max_rows:
                break

            try:
                day = int(row[expected_columns['Day']])
                month = str(row[expected_columns['Month']]).strip()
                year = int(row[expected_columns['Year']])

                time_str = str(row[expected_columns['Time']])
                if isinstance(row[expected_columns['Time']], pd.Timestamp):
                    ts = row[expected_columns['Time']]
                    time_str = ts.strftime('%H:%M:%S') + f'.{ts.microsecond // 1000:03d}'
                elif len(time_str.split('.')) == 1:
                    time_str += '.000'  

                timestamp = datetime.strptime(
                    f"{day} {month} {year} {time_str}",
                    '%d %b %Y %H:%M:%S.%f'
                )

                row_date = timestamp.date()
                if row_date < current_date:
                    logger.warning(f"Row {row.name}: Timestamp {timestamp} is before current date {current_date}")

                time_formatted = timestamp.strftime('%d %b %Y %H:%M:%S') + f'.{timestamp.microsecond // 1000:03d}'

                azimuth = float(row[expected_columns['Azimuth']])
                elevation = float(row[expected_columns['Elevation']])

                if not (0 <= azimuth <= 360 and 0 <= elevation <= 90):
                    logger.warning(f"Skipping row {row.name}: Invalid angles - azimuth={azimuth}, elevation={elevation}")
                    continue

                data_list.append((azimuth, elevation, time_formatted))

            except (ValueError, TypeError) as e:
                logger.error(f"Error processing row {row.name}: {e}")
                continue

        if not data_list:
            raise ValueError("Не найдено валидных данных в файле.")

        logger.info(f"Total commands: {len(data_list)}")
        return data_list

    except FileNotFoundError:
        raise FileNotFoundError(f"Файл не найден: {file_path}")
    except ValueError as ve:
        raise ve
    except Exception as e:
        raise Exception(f"Ошибка парсинга файла Excel: {e}")