// A table whose cells are given by `render(row)` (an array). Agent data is always rendered as React text, never as HTML. The table scrolls
// sideways inside its own box on a narrow screen, so the page itself never scrolls sideways. On a phone each row becomes a card with its column
// name beside each value (explicit table roles keep the table semantics for assistive technology when the display type changes).
export default function DataTable({ cols, rows, render, rowKey }) {
  return (
    <div className="tscroll phone-cards">
      <table role="table">
        <thead role="rowgroup">
          <tr role="row">
            {cols.map((c, i) => (
              <th key={i} role="columnheader">{c}</th>
            ))}
          </tr>
        </thead>
        <tbody role="rowgroup">
          {rows.length ? (
            rows.map((r, n) => (
              <tr key={rowKey ? rowKey(r) : n} role="row">
                {render(r).map((c, i) => (
                  <td key={i} role="cell" data-label={cols[i] || undefined}>{c}</td>
                ))}
              </tr>
            ))
          ) : (
            <tr role="row">
              <td role="cell" colSpan={cols.length} className="mut">
                Nothing here.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
