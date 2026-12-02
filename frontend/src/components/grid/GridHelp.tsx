import { InfoTip } from '@/components/ui'

/** The (i) beside a sheet: how to add a line under another, take one out, and the keys that do the same. */
export function GridHelp({ numbered = false, align = 'left' }: { numbered?: boolean; align?: 'left' | 'right' }) {
  return (
    <InfoTip title="Adding and removing lines" align={align} wide>
      <ul className="list-disc space-y-1 pl-4">
        <li><b>A line under another</b> (a sub-item): press <b>+</b> at the end of that row, or click the row and press <b>Ctrl+Enter</b>. An empty row opens under it; type in it.</li>
        <li><b>A line above</b>: click a row and press <b>Ctrl+Shift++</b>.</li>
        <li><b>Take a line out</b>: press the <b>bin</b> at the end of the row, or select rows and press <b>Ctrl+-</b>. The lines under it move up.</li>
        <li><b>Made a mistake?</b> <b>Ctrl+Z</b> takes back the last change.</li>
        <li>Paste many lines at once straight from Excel with <b>Ctrl+V</b>.</li>
        {numbered && <li>The <b>Activity No.</b> fills in by itself when a new line gets its description, and the lines after it are numbered again.</li>}
        <li>Nothing is kept until you press <b>Save</b>.</li>
      </ul>
    </InfoTip>
  )
}
