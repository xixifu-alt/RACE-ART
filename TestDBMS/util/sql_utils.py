"""SQL utility functions"""
import re
from typing import List, Set


def clean_sql(sql: str) -> str:
    """Clean SQL statement, remove comments, Markdown markers, explanatory text and extra whitespace
    
    Args:
        sql: Original SQL string
        
    Returns:
        Cleaned SQL string
    """
    # Remove Markdown code block markers
    sql = sql.strip()
    
    # Handle ```sql ... ``` or ``` ... ``` format
    if sql.startswith("```sql"):
        sql = sql[6:]  # Remove leading ```sql
    elif sql.startswith("```"):
        sql = sql[3:]  # Remove leading ```
    
    # Remove trailing code block markers
    if sql.endswith("```"):
        sql = sql[:-3]
    
    # Remove possible trailing ```;
    if sql.endswith("```;"):
        sql = sql[:-4] + ";"
    
    sql = sql.strip()
    
    # Remove all markdown headers (### 1. Schema (DDL), ### 2. Data (DML), etc.)
    sql = re.sub(r'^#{1,6}\s+.*$', '', sql, flags=re.MULTILINE)
    
    # Remove explanatory paragraphs and headers
    lines = []
    skip_explanation = False
    
    for line in sql.splitlines():
        line_stripped = line.strip()
        
        # Detect markdown-style headers or explanatory paragraphs
        if line_stripped.startswith('#'):
            continue
        
        # Detect explanatory text paragraphs
        explanation_keywords = [
            'explanation', 'note:', 'description:', 'this test', 'this query',
            'the schema', 'the table', 'sample data', 'test case', 'features:',
            'requirements:', 'testing', 'comprehensively'
        ]
        
        if any(line_stripped.lower().startswith(keyword) for keyword in explanation_keywords):
            skip_explanation = True
            continue
        
        # If in explanation paragraph, stop skipping when SQL keywords are encountered
        if skip_explanation:
            if line_stripped and any(line_stripped.upper().startswith(kw) for kw in 
                                    ['CREATE', 'INSERT', 'SELECT', 'UPDATE', 'DELETE', 
                                     'DROP', 'ALTER', 'WITH', 'BEGIN', 'COMMIT']):
                skip_explanation = False
            else:
                continue
        
        # Remove single-line comments (-- comment)
        if '--' in line:
            # Check if -- is inside a string
            in_string = False
            quote_char = None
            comment_pos = -1
            
            for i, char in enumerate(line):
                if char in ('"', "'") and (i == 0 or line[i-1] != '\\'):
                    if not in_string:
                        in_string = True
                        quote_char = char
                    elif char == quote_char:
                        in_string = False
                        quote_char = None
                elif char == '-' and i < len(line) - 1 and line[i+1] == '-' and not in_string:
                    # Found comment
                    comment_pos = i
                    break
            
            if comment_pos >= 0:
                line = line[:comment_pos]
        
        stripped = line.strip()
        if stripped:
            lines.append(line)
    
    # Remove multi-line comments (/* ... */)
    sql = "\n".join(lines)
    sql = re.sub(r'/\*.*?\*/', '', sql, flags=re.DOTALL)
    
    # Remove extra blank lines (keep at most one blank line)
    sql = re.sub(r'\n\s*\n\s*\n+', '\n\n', sql)
    
    # Ensure ends with semicolon (if not empty and doesn't end with semicolon)
    sql = sql.strip()
    if sql and not sql.endswith(";"):
        sql += ";"
    
    return sql


def extract_sql_statements(sql: str) -> List[str]:
    """Extract individual SQL statements from SQL text
    
    Args:
        sql: SQL text
        
    Returns:
        List of SQL statements
    """
    # Simple split by semicolon (doesn't handle semicolons inside strings)
    statements = []
    current = []
    in_string = False
    string_char = None
    
    for char in sql:
        if char in ('"', "'") and not in_string:
            in_string = True
            string_char = char
        elif char == string_char and in_string:
            in_string = False
            string_char = None
        elif char == ';' and not in_string:
            stmt = ''.join(current).strip()
            if stmt:
                statements.append(stmt)
            current = []
            continue
        
        current.append(char)
    
    # Add last statement (if any)
    stmt = ''.join(current).strip()
    if stmt:
        statements.append(stmt)
    
    return statements


def normalize_sql(sql: str) -> str:
    """Normalize SQL statement for deduplication comparison
    
    Args:
        sql: SQL statement
        
    Returns:
        Normalized SQL string
    """
    # Clean SQL
    sql = clean_sql(sql)
    
    # Convert to lowercase
    sql = sql.lower()
    
    # Remove extra whitespace
    sql = re.sub(r'\s+', ' ', sql).strip()
    
    return sql


def contains_sql_keywords(text: str) -> bool:
    """Check if text contains SQL keywords
    
    Args:
        text: Text to check
        
    Returns:
        Whether it contains SQL keywords
    """
    keywords = [
        'select', 'insert', 'update', 'delete', 'create', 'drop',
        'alter', 'table', 'index', 'view', 'where', 'from', 'join',
        'group by', 'order by', 'having', 'union', 'with', 'as'
    ]
    
    text_lower = text.lower()
    for keyword in keywords:
        if keyword in text_lower:
            return True
    
    return False


def get_sql_hash(sql: str) -> str:
    """Get hash value of SQL statement for deduplication
    
    Args:
        sql: SQL statement
        
    Returns:
        Hash value string
    """
    import hashlib
    normalized = normalize_sql(sql)
    return hashlib.md5(normalized.encode()).hexdigest()

