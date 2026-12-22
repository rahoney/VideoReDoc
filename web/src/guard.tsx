import { Component, type ReactNode } from 'react'

type Props = { source: string; fallback: ReactNode; children: ReactNode }
type State = { failed: boolean }

/** Isolates runtime rendering errors in visual blocks so one malformed block never breaks the chat. */
export class FigureGuard extends Component<Props, State> {
  state: State = { failed: false }

  static getDerivedStateFromError(): State {
    return { failed: true }
  }

  componentDidUpdate(prev: Props) {
    if (this.state.failed && prev.source !== this.props.source) {
      this.setState({ failed: false })
    }
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children
  }
}
