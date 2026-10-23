"""
Dataset Loader module for CSV and Excel retail transaction files.
Safe, immutable loading with sheet detection, sampling, and identifier preservation.
"""

from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union, BinaryIO
import io
import os
import openpyxl
import pandas as pd


# Known identifier fields that must be treated as strings
IDENTIFIER_COLUMNS = [
    "Invoice", "InvoiceNo", "invoice_no", "invoice", "StockCode", "stock_code",
    "Customer ID", "CustomerID", "customer_id", "cust_id"
]


def format_bytes(size: int) -> str:
    """Format byte count to readable string."""
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size < 1024:
            return f"{size:.2f} {unit}"
        size /= 1024
    return f"{size:.2f} PB"


class DatasetLoader:
    """Inspects and loads retail transaction data files safely."""

    @staticmethod
    def inspect_file(
        source: Union[str, Path, BinaryIO], filename: Optional[str] = None
    ) -> Dict[str, any]:
        """
        Inspect file metadata without loading the entire dataset into memory.
        """
        file_path: Optional[Path] = None
        if isinstance(source, (str, Path)):
            file_path = Path(source)
            if not file_path.exists():
                raise FileNotFoundError(f"File not found: {file_path}")
            fname = file_path.name
            size_bytes = file_path.stat().st_size
        else:
            fname = filename or "uploaded_file"
            # Get size of stream
            source.seek(0, io.SEEK_END)
            size_bytes = source.tell()
            source.seek(0)

        extension = Path(fname).suffix.lower()
        if extension not in [".csv", ".xlsx", ".xls"]:
            raise ValueError(
                f"Unsupported file format '{extension}'. Only CSV (.csv) and Excel (.xlsx, .xls) are supported."
            )

        sheet_names: List[str] = []
        if extension in [".xlsx", ".xls"]:
            if file_path:
                wb = openpyxl.load_workbook(file_path, read_only=True)
                sheet_names = wb.sheetnames
                wb.close()
            else:
                wb = openpyxl.load_workbook(source, read_only=True)
                sheet_names = wb.sheetnames
                wb.close()
                source.seek(0)

        return {
            "filename": fname,
            "file_path": str(file_path) if file_path else None,
            "extension": extension,
            "size_bytes": size_bytes,
            "size_formatted": format_bytes(size_bytes),
            "is_excel": extension in [".xlsx", ".xls"],
            "sheet_names": sheet_names,
        }

    @staticmethod
    def load_data(
        source: Union[str, Path, BinaryIO],
        sheet_name: Optional[Union[str, int, List[Union[str, int]]]] = None,
        sample_size: Optional[int] = None,
        filename: Optional[str] = None,
    ) -> Tuple[pd.DataFrame, Dict[str, any]]:
        """
        Loads dataset with identifier type protection and immutability.
        
        Args:
            source: File path or file-like buffer
            sheet_name: Sheet to load for Excel. If None for Excel, loads all sheets stacked.
            sample_size: Max rows to load (None for all)
            filename: Required if source is a stream
            
        Returns:
            Tuple of (DataFrame, metadata_dict)
        """
        metadata = DatasetLoader.inspect_file(source, filename=filename)
        extension = metadata["extension"]

        dtype_spec = {col: str for col in IDENTIFIER_COLUMNS}

        if extension == ".csv":
            read_kwargs = {
                "dtype": dtype_spec,
                "low_memory": False,
            }
            if sample_size is not None and sample_size > 0:
                read_kwargs["nrows"] = sample_size

            # Multi-encoding support with graceful fallback
            encodings = ["utf-8", "latin1", "utf-8-sig", "cp1252"]
            df = None
            last_err = None

            for enc in encodings:
                try:
                    if isinstance(source, (str, Path)):
                        df = pd.read_csv(source, encoding=enc, **read_kwargs)
                    else:
                        source.seek(0)
                        df = pd.read_csv(source, encoding=enc, **read_kwargs)
                    metadata["encoding"] = enc
                    break
                except UnicodeDecodeError as e:
                    last_err = e
                    continue
                except pd.errors.EmptyDataError:
                    raise ValueError("Uploaded CSV file is completely empty (0 bytes or no tabular content).")
                except Exception as e:
                    last_err = e
                    break

            if df is None:
                raise ValueError(f"Failed to parse CSV file: {last_err or 'Unreadable format or encoding error.'}")

        else:  # Excel
            excel_source = source if isinstance(source, (str, Path)) else source
            if not isinstance(source, (str, Path)):
                source.seek(0)

            try:
                sheets = metadata["sheet_names"]
                if sheet_name is not None:
                    # Load specific sheet
                    df = pd.read_excel(
                        excel_source,
                        sheet_name=sheet_name,
                        dtype=dtype_spec,
                        nrows=sample_size,
                    )
                else:
                    # If multiple sheets exist (e.g. Online Retail II has Year 2009-2010 and Year 2010-2011),
                    # load and stack them.
                    if len(sheets) > 1:
                        dfs = []
                        for sheet in sheets:
                            sheet_sample = (
                                sample_size // len(sheets)
                                if sample_size is not None
                                else None
                            )
                            sheet_df = pd.read_excel(
                                excel_source,
                                sheet_name=sheet,
                                dtype=dtype_spec,
                                nrows=sheet_sample,
                            )
                            sheet_df["_source_sheet"] = sheet
                            dfs.append(sheet_df)
                        df = pd.concat(dfs, ignore_index=True)
                    else:
                        df = pd.read_excel(
                            excel_source,
                            sheet_name=0,
                            dtype=dtype_spec,
                            nrows=sample_size,
                        )
            except Exception as e:
                raise ValueError(f"Failed to read Excel workbook: {str(e)}")

        if df is None or len(df) == 0 or df.shape[1] == 0:
            raise ValueError("Uploaded file contains no readable tabular rows or valid records.")

        # Clean customer_id if float representations exist (e.g., '12345.0' -> '12345')
        for cust_col in ["Customer ID", "CustomerID", "customer_id"]:
            if cust_col in df.columns:
                df[cust_col] = (
                    df[cust_col]
                    .astype(str)
                    .str.replace(r"\.0$", "", regex=True)
                    .replace({"nan": None, "None": None, "": None})
                )

        metadata["total_rows"] = int(len(df))
        metadata["total_columns"] = int(df.shape[1])
        metadata["column_names"] = list(df.columns)
        metadata["is_sampled"] = sample_size is not None and sample_size > 0

        return df, metadata

    @classmethod
    def load_dataset(cls, source: Union[str, Path, BinaryIO], **kwargs) -> pd.DataFrame:
        """Convenience method returning directly the loaded DataFrame."""
        df, _ = cls.load_data(source, **kwargs)
        return df

