"""DBMS test target base class"""
import os
import time
from abc import ABC, abstractmethod
from enum import Enum
from typing import List, Tuple, Optional, Dict, Any

from TestDBMS.util.logger import Logger, LogLevel
from TestDBMS.util.sql_utils import clean_sql, normalize_sql, get_sql_hash


class FResult(Enum):
    """Fuzzing result enumeration"""
    SAFE = 1  # Execution successful, no errors
    FAILURE = 2  # Execution failed (syntax errors and other expected errors)
    ERROR = 3  # Potential bug found (crash, assertion failure, etc.)
    TIMED_OUT = 4  # Execution timeout
    INVALID = 5  # Invalid SQL (LLM generation quality issue)


class Target(ABC):
    """DBMS test target base class
    
    All DBMS target classes should inherit from this base class and implement abstract methods
    """
    
    def __init__(
        self,
        dbms_type: str,
        output_folder: str,
        timeout: int = 30,
        log_level: int = LogLevel.INFO.value,
        **kwargs
    ):
        """Initialize target
        
        Args:
            dbms_type: DBMS type (sqlite, mysql, postgresql, duckdb)
            output_folder: Output folder path
            timeout: Execution timeout (seconds)
            log_level: Log level
            **kwargs: Other configuration parameters
        """
        self.dbms_type = dbms_type
        self.output_folder = output_folder
        self.timeout = timeout
        self.current_time = time.time()
        
        # Create output directory
        os.makedirs(output_folder, exist_ok=True)
        
        # Initialize loggers
        self.logger = Logger(output_folder, f"log_{dbms_type}.txt", log_level)
        self.gen_logger = Logger(output_folder, f"log_generation_{dbms_type}.txt", log_level)
        self.val_logger = Logger(output_folder, f"log_validation_{dbms_type}.txt", log_level)
        
        # Statistics
        self.stats = {
            "total_generated": 0,
            "safe_count": 0,
            "failure_count": 0,
            "error_count": 0,
            "timeout_count": 0,
            "invalid_count": 0,
        }
        
        # SQL deduplication set
        self.sql_hashes: set = set()
        
        # Error records list
        self.error_records = []
        
        self.logger.info(f"Initialized {dbms_type} test target")
    
    def is_duplicate(self, sql: str) -> bool:
        """Check if SQL is duplicate
        
        Args:
            sql: SQL statement
            
        Returns:
            Whether it is duplicate
        """
        sql_hash = get_sql_hash(sql)
        if sql_hash in self.sql_hashes:
            return True
        self.sql_hashes.add(sql_hash)
        return False
    
    def save_sql(self, sql: str, index: int) -> str:
        """Save SQL to file
        
        Args:
            sql: SQL statement (original, may contain comments and Markdown markers)
            index: File index
            
        Returns:
            Saved file path
        """
        # Clean SQL, remove comments, Markdown markers, etc.
        cleaned_sql = clean_sql(sql)
        
        filename = os.path.join(self.output_folder, f"{index}.fuzz")
        with open(filename, "w", encoding="utf-8") as f:
            f.write(cleaned_sql)
        return filename
    
    def update_stats(self, result: FResult):
        """Update statistics
        
        Args:
            result: Test result
        """
        self.stats["total_generated"] += 1
        
        if result == FResult.SAFE:
            self.stats["safe_count"] += 1
        elif result == FResult.FAILURE:
            self.stats["failure_count"] += 1
        elif result == FResult.ERROR:
            self.stats["error_count"] += 1
        elif result == FResult.TIMED_OUT:
            self.stats["timeout_count"] += 1
        elif result == FResult.INVALID:
            self.stats["invalid_count"] += 1
    
    def record_error(self, sql_file: str, result: FResult, message: str):
        """Record error information
        
        Args:
            sql_file: SQL file path
            result: Test result
            message: Error message
        """
        error_record = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "sql_file": sql_file,
            "result": result.name,
            "message": message
        }
        self.error_records.append(error_record)
    
    def save_error_records(self):
        """Save error records to CSV file"""
        if not self.error_records:
            return
        
        import csv
        
        csv_file = os.path.join(self.output_folder, f"errors_{self.dbms_type}.csv")
        
        try:
            with open(csv_file, "w", encoding="utf-8", newline='') as f:
                fieldnames = ["timestamp", "sql_file", "result", "message"]
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                
                writer.writeheader()
                for record in self.error_records:
                    writer.writerow(record)
            
            self.logger.info(f"Error records saved to: {csv_file}")
        
        except Exception as e:
            self.logger.info(f"Failed to save error records: {e}")
    
    def print_stats(self):
        """Print statistics"""
        self.logger.info("=" * 60)
        self.logger.info(f"{self.dbms_type} Test Statistics")
        self.logger.info("=" * 60)
        self.logger.info(f"Total generated: {self.stats['total_generated']}")
        self.logger.info(f"Successful execution: {self.stats['safe_count']}")
        self.logger.info(f"Execution failed: {self.stats['failure_count']}")
        self.logger.info(f"Errors found: {self.stats['error_count']}")
        self.logger.info(f"Execution timeout: {self.stats['timeout_count']}")
        self.logger.info(f"Invalid SQL: {self.stats['invalid_count']}")
        self.logger.info("=" * 60)
    
    @abstractmethod
    def validate_sql(self, sql_file: str) -> Tuple[FResult, str]:
        """Validate SQL file
        
        Args:
            sql_file: SQL file path
            
        Returns:
            (Result enumeration, error message)
        """
        pass
    
    @abstractmethod
    def setup_dbms(self) -> bool:
        """Setup DBMS environment
        
        Returns:
            Whether setup was successful
        """
        pass
    
    @abstractmethod
    def cleanup_dbms(self):
        """Cleanup DBMS environment"""
        pass
    
    @abstractmethod
    def get_coverage(self) -> Dict[str, Any]:
        """Get coverage information
        
        Returns:
            Dictionary containing line coverage, branch coverage, module coverage
        """
        pass
    
    def clean_sql(self, sql: str) -> str:
        """Clean SQL statement
        
        Args:
            sql: Original SQL
            
        Returns:
            Cleaned SQL
        """
        return clean_sql(sql)
    
    def filter_sql(self, sql: str) -> bool:
        """Filter SQL, determine if valid
        
        Args:
            sql: SQL statement
            
        Returns:
            Whether it is valid
        """
        # Basic check: not empty and contains SQL keywords
        if not sql or not sql.strip():
            return False
        
        sql_lower = sql.lower()
        keywords = ['select', 'insert', 'update', 'delete', 'create', 'drop', 'alter']
        
        return any(keyword in sql_lower for keyword in keywords)

